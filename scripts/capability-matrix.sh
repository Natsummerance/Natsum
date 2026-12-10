#!/bin/bash
# Capability sweep for the Natsum local service — real tasks, real artifacts.
# Usage: bash /tmp/cap-matrix.sh   (expects 5279 up; writes report to stdout)
B=http://127.0.0.1:5279/natsum-files/v1/natsum
H=(-H "Origin: http://127.0.0.1:5279" -H "Content-Type: application/json")
W=/Users/summer/Natsum Workspace
say(){ echo; echo "===== $*"; }
post(){ curl -s -m "${3:-20}" -X POST "$B/$1" "${H[@]}" -d "$2"; }

say "services describe (adapter coverage)"
post services '{"op":"describe"}' 15 | head -c 400; echo

say "kernels list"
post kernels '{"op":"list"}' 15 | python3 -c "import json,sys; d=json.load(sys.stdin); v=d.get('value',d); ks=v.get('kernels') or v.get('executors') or v; print([ (k.get('id'),k.get('ready')) for k in ks ] if isinstance(ks,list) else ks)" 2>/dev/null || echo PARSE-FAIL

say "models list"
post models '{"op":"list"}' 15 | head -c 200; echo

say "workspace info / readdir / read-text"
post "" '{"x":1}' 1 >/dev/null 2>&1
curl -s -m 15 -X POST http://127.0.0.1:5279/natsum-files/v1/workspace/info "${H[@]}" -d '{}' | head -c 160; echo
curl -s -m 15 -X POST http://127.0.0.1:5279/natsum-files/v1/files/readdir "${H[@]}" -d "{\"path\":\"$W\"}" | head -c 160; echo

say "chat per executor (real tasks)"
run_chat(){ K=$1; TASK=$2; SID="cap-$K-$$"; REV=$(post modes "{\"op\":\"permission\",\"sessionId\":\"$SID\",\"value\":\"workspace-write\"}" 10 | python3 -c "import json,sys;print(json.load(sys.stdin)['value']['revision'])" 2>/dev/null); RID=$(python3 -c "import uuid;print(uuid.uuid4())"); curl -s -N -m 240 -X POST "$B/chat" "${H[@]}" -d "{\"provider\":\"oMLX\",\"model\":\"Qwen4-35B-A3B-SC117-UD-Q8_K_XL\",\"effort\":\"high\",\"executor\":\"$K\",\"task\":\"chat\",\"sessionId\":\"$SID\",\"modeRevision\":$REV,\"messages\":[{\"role\":\"user\",\"content\":\"$TASK\"}],\"requestId\":\"$RID\"}" > /tmp/cap-$K.ndjson 2>&1; python3 - "$K" "$SID" <<'PYEOF'
import json,sys,os
k,sid=sys.argv[1],sys.argv[2]
tools=[];ans="";state="";err=""
for line in open(f"/tmp/cap-{k}.ndjson"):
    line=line.strip()
    if not line:continue
    try:e=json.loads(line)
    except:continue
    f=e.get("data",{}).get("frame",e)
    if f.get("kind")=="tool":tools.append((f.get("name"),f.get("state")))
    if f.get("kind")=="error":err=str(f.get("message"))[:120]
    if f.get("kind")=="run_end":ans=str(f.get("turn",{}).get("answer"))[:120];state=f.get("turn",{}).get("state")
    if f.get("kind")=="done":state=state or "done"
print(f"  tools={tools[:4]} state={state} err={err}")
print(f"  answer={ans}")
PYEOF
}
run_chat pi "用 write 工具在工作区写入 cap-pi.txt，内容一行：pi ok，然后 read 回来验证。"
run_chat codex "用工具在工作区写入 cap-codex.txt，内容一行：codex ok，然后读回验证。"
run_chat claude "用工具在工作区写入 cap-claude.txt，内容一行：claude ok，然后读回验证。"
run_chat dsh "用工具在工作区写入 cap-dsh.txt，内容一行：dsh ok，然后读回验证。"
run_chat zcode "用工具在工作区写入 cap-zcode.txt，内容一行：zcode ok，然后读回验证。"
run_chat opencode "用工具在工作区写入 cap-opencode.txt，内容一行：opencode ok，然后读回验证。"
run_chat loop "用工具在工作区写入 cap-loop.txt，内容一行：loop ok，然后读回验证。"

say "artifacts on disk"
ls -la "$W"/cap-*.txt 2>/dev/null | head -10

say "history list / title / purge"
post history '{"op":"list"}' 15 | head -c 200; echo
say "settings read"
post settings '{}' 15 | python3 -c "import json,sys;v=json.load(sys.stdin)['value']['values'];print('revision',json.load(open('/dev/null')) if False else len(v))" 2>/dev/null || post settings '{}' 15 | head -c 120; echo
say "DONE"