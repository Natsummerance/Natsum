"""Own the bundled loopback account services when no Deeksuck instance is configured."""
import atexit
import http.client
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import host_process
from host_platform import EXE, TARGET
import sys
import threading
import time
from omlx import ModelError
from local_services import settings

ROOT=Path(__file__).resolve().parents[2]
lock=threading.Lock()
children=[]
managed_url=None
managed_core_port=None
def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        return s.getsockname()[1]
def ready(number,path):
    try:
        c=http.client.HTTPConnection("127.0.0.1",number,timeout=.5)
        c.request("GET",path);r=c.getresponse();r.read(1024);c.close()
        return r.status==200
    except (OSError,http.client.HTTPException):return False
def stop():
    global managed_url,managed_core_port
    for child in reversed(children):
        if child.poll() is None:
            child.terminate()
            try:child.wait(timeout=5)
            except subprocess.TimeoutExpired:child.kill();child.wait()
    children.clear();managed_url=None;managed_core_port=None
atexit.register(stop)

def prepare():
    global managed_url,managed_core_port
    with lock:
        if managed_url and all(p.poll() is None for p in children):return managed_url
        if children:stop()
        if settings().get("deeksuckBaseUrl") or settings().get("deeksuckPort"):
            raise ModelError(503,"account_unavailable","配置的本机 Deeksuck 服务未启动")
        home=os.environ.get("NATSUM_DATA_ROOT")
        if not home:raise ModelError(503,"account_unavailable","此启动方式没有内置账号运行目录")
        state=Path(home)/"deeksuck"
        state.mkdir(parents=True,exist_ok=True,mode=0o700)
        secret=state/"session-secret"
        if not secret.exists():
            fd=os.open(secret,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w") as stream:stream.write(secrets.token_urlsafe(48))
        core=ROOT/"runtime/deps/new-api"/("new-api"+EXE)
        if not core.is_file():raise ModelError(503,"account_unavailable","账号内核未包含在当前构建中")
        core_port,gateway_port=port(),port()
        managed_core_port=core_port
        package=ROOT/"runtime/py-services"
        platform=TARGET
        abi=f"cp{sys.version_info.major}{sys.version_info.minor}"
        paths=[package/(platform+"-"+abi),package/(platform+"-cp311"),ROOT/"backend/natsum-deeksuck/site"]
        env={k:v for k,v in os.environ.items() if k in ("PATH","LANG","TMPDIR")}
        env.update(PYTHONPATH=os.pathsep.join(str(p) for p in paths if p.is_dir()),PYTHONDONTWRITEBYTECODE="1",
                   DEEKSUCK_STATE=str(state),DEEKSUCK_CORE_URL=f"http://127.0.0.1:{core_port}",
                   DEEKSUCK_ADAPTER_URL=f"http://127.0.0.1:{core_port}",
                   HTTP_PROXY="http://127.0.0.1:9",HTTPS_PROXY="http://127.0.0.1:9",NO_PROXY="127.0.0.1,localhost,::1")
        core_env={**env,"PORT":str(core_port),"SQLITE_PATH":str(state/"new-api.db"),
                  "SESSION_SECRET":secret.read_text(),"ENABLE_PPROF":"false","GIN_MODE":"release","GOMAXPROCS":"2"}
        log=(state/"services.log").open("ab")
        try:
            from native import sandbox
            children.append(host_process.spawn(sandbox([str(core),"--port",str(core_port)]),cwd=state,env=core_env,stdin=subprocess.DEVNULL,stdout=log,stderr=log))
            for _ in range(160):
                if ready(core_port,"/api/status"):break
                if children[-1].poll() is not None:raise RuntimeError("account core stopped")
                time.sleep(.1)
            else:raise RuntimeError("account core startup timeout")
            command=[sys.executable,"-m","uvicorn","backend.server:create_app","--factory",
                     "--host","127.0.0.1","--port",str(gateway_port),"--no-access-log"]
            children.append(host_process.spawn(sandbox(command),cwd=state,env=env,stdin=subprocess.DEVNULL,stdout=log,stderr=log))
            for _ in range(160):
                if ready(gateway_port,"/api/health"):
                    managed_url=f"http://127.0.0.1:{gateway_port}"
                    return managed_url
                if children[-1].poll() is not None:raise RuntimeError("account gateway stopped")
                time.sleep(.1)
            raise RuntimeError("account gateway startup timeout")
        except (OSError,RuntimeError) as error:
            stop()
            raise ModelError(503,"account_unavailable","内置账号服务启动失败，请查看 Natsum/deeksuck/services.log") from error
        finally:log.close()


def core_request(method,path,payload=None):
    if managed_core_port is None:raise ModelError(409,"account_not_managed","当前关联的是已有本机账号服务")
    c=http.client.HTTPConnection("127.0.0.1",managed_core_port,timeout=10)
    try:
        c.request(method,path,None if payload is None else json.dumps(payload),{"Content-Type":"application/json"})
        r=c.getresponse();value=json.loads(r.read(1024*1024))
        if r.status!=200 or value.get("success") is False:
            raise ModelError(400,"account_setup_failed",str(value.get("message") or "本地账号初始化失败")[:300])
        return value
    finally:c.close()
def needs_setup():
    return managed_core_port is not None and not core_request("GET","/api/setup").get("data",{}).get("status")
def setup(payload):
    with lock:
        if not needs_setup():raise ModelError(409,"account_initialized","本地账号服务已经初始化")
        if (not isinstance(payload,dict) or set(payload)!={"username","password"}
            or not isinstance(payload["username"],str) or not 1<=len(payload["username"])<=12
            or not isinstance(payload["password"],str) or not 8<=len(payload["password"])<=128):
            raise ModelError(400,"invalid_setup","管理员用户名需要 1–12 个字符，密码需要 8–128 个字符")
        core_request("POST","/api/setup",{"username":payload["username"],"password":payload["password"],
            "confirmPassword":payload["password"],"SelfUseModeEnabled":True,"DemoSiteEnabled":False})
        return {"initialized":True}
