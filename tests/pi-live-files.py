"""One user-authorized local Qwen4 acceptance; never loads a model or touches existing chat state."""
import http.client, json, secrets, subprocess, sys, tempfile
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
MODEL = "Qwen4-35B-A3B-SC117-UD-Q8_K_XL"
ORIGIN = "http://127.0.0.1:5198"

def run():
    result = {"model":MODEL,"executor":"pi","ok":False,"tools":[],"approvals":0}
    with tempfile.TemporaryDirectory(prefix="natsum-pi-check-") as folder:
        root=Path(folder)
        marker="checked-"+secrets.token_hex(4)
        (root/"input.txt").write_text(marker)
        proc=subprocess.Popen([sys.executable,"-u",str(ROOT/"backend/natsum-service/service.py"),"--port","0","--origin",ORIGIN,"--workspace",folder,"--enable-omlx"],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        try:
            port=json.loads(proc.stdout.readline())["port"]
            def post(path,value):
                conn=http.client.HTTPConnection("127.0.0.1",port,timeout=100)
                conn.request("POST","/v1/natsum/"+path,json.dumps(value).encode(),{"Origin":ORIGIN,"Content-Type":"application/json","X-Natsum-Intent":"1","Sec-Fetch-Site":"same-origin"})
                reply=conn.getresponse()
                if reply.status!=200:
                    raise RuntimeError(path+" HTTP "+str(reply.status))
                return reply
            model=next((m for m in json.load(post("models",{}))["value"]["models"] if m["id"]==MODEL),{})
            if not model.get("loaded"):
                raise RuntimeError("目标模型尚未驻留，未触发加载")
            result["engine"]=model.get("engine")
            sid=secrets.token_hex(12)
            mode=json.load(post("modes",{"op":"permission","sessionId":sid,"value":"workspace-write"}))["value"]
            req={"requestId":sid,"sessionId":sid,"modeRevision":mode["revision"],"executor":"pi","provider":"oMLX","model":MODEL,"effort":"xhigh","maxOutputTokens":1024,
                 "messages":[{"role":"user","content":"请用 read_file 读取 input.txt，用 write_file 把完整内容原样写到 result.txt。写完只回复文件内的字符串。"}]}
            answer=""
            with post("chat",req) as response:
                assert response.getheader("X-Natsum-Executor")=="pi"
                for line in response:
                    ev=json.loads(line)
                    if ev["kind"]=="approval":
                        allowed=ev["name"]=="write_file" and ev.get("summary")=="result.txt" and marker in ev.get("preview","") and not result["approvals"]
                        json.load(post("approval",{"id":ev["id"],"requestId":sid,"allow":bool(allowed)}))
                        if allowed: result["approvals"]+=1
                    if ev["kind"]=="tool" and ev.get("state")=="succeeded": result["tools"].append(ev["name"])
                    if ev["kind"]=="error": raise RuntimeError(ev["message"])
                    if ev["kind"]=="text": answer+=ev["text"]
                    if ev["kind"]=="usage": result["steps"]=ev["usage"].get("model_steps")
            result["fileMatches"]=(root/"result.txt").read_text()==marker
            result["answerMatches"]=answer.strip()==marker
            result["ok"]=result["fileMatches"] and result["answerMatches"] and result["approvals"]==1 and all(t in result["tools"] for t in ("read_file","write_file"))
        except Exception as ex:
            result["error"]=str(ex)[:160]
        finally:
            proc.terminate()
            proc.wait(timeout=5)
        return result

if __name__=="__main__":
    result=run()
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(0 if result["ok"] else 1)

