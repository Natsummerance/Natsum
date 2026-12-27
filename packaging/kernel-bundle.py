"""Assemble platform-specific redistributable kernels from pinned build inputs."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from core import ROOT, OUT
from dsh_sharp import check_source, inspect_archive

platform = sys.argv[1]
mac = platform == "darwin-arm64"
if not mac and platform != "linux-x64":
    raise ValueError(platform)
linux = OUT / "kernels/linux"
deps = ROOT / "runtime/deps"
codex_triple = "aarch64-apple-darwin" if mac else "x86_64-unknown-linux-musl"
loop_triple = "aarch64-apple-darwin" if mac else "x86_64-unknown-linux-gnu"
codex_dir = "backend/natsum-codex/node_modules/@openai/codex-" + platform
dsh = (deps if mac else linux) / "dsh/node_modules"
if mac:
    check_source(dsh)
pi_candidates=[ROOT/'backend/natsum-pi/node_modules',ROOT.parents[1]/'toolchains/node-tools/pi/node_modules']
pi=next((p for p in pi_candidates if (p/'@earendil-works/pi-coding-agent/dist/bundle/cli.js').is_file()),None)
if pi is None:raise FileNotFoundError('Prepare the locked Pi CLI with packaging/pi-assets.py')
items = [
    (deps/"opencode/opencode" if mac else linux/"opencode/opencode", "runtime/deps/opencode/opencode"),
    (deps/f"loop/loop-{loop_triple}/loop" if mac else linux/"loop/loop", f"runtime/deps/loop/loop-{loop_triple}/loop"),
    ((ROOT/codex_dir if mac else linux/"codex/package")/"vendor"/codex_triple, f"{codex_dir}/vendor/{codex_triple}"),
    (dsh, "backend/natsum-dsh/node_modules"),
    (pi, "backend/natsum-pi/node_modules"),
    (deps/"file-tools"/platform, "runtime/deps/file-tools"),
    (deps/"chisel"/platform, "runtime/deps/chisel"),
    (deps/"zcode", "runtime/deps/zcode"),
    (ROOT/"backend/natsum-pi/upstream/LICENSE", "licenses/pi/LICENSE"),
    (OUT/"cache"/("new-api-darwin" if mac else "new-api-linux"),"runtime/deps/new-api/new-api"),
    (ROOT/"runtime/py-services"/("darwin-arm64-cp313" if mac else "linux-x64-cp311"),"runtime/py-services/"+("darwin-arm64-cp313" if mac else "linux-x64-cp311")),
]
addon = "@deepseek-ai/node-addon-system-" + platform
if not (dsh/addon/"package.json").is_file() and mac:
    items.append((ROOT/"backend/natsum-dsh/node_modules"/addon, "backend/natsum-dsh/node_modules/"+addon))
if not mac:
    items.append((deps/'zcode-linux','runtime/deps/zcode'))
    for abi in ("cp312","cp313","cp314"):
        module=ROOT/"runtime/py-services"/("linux-x64-"+abi)
        if module.is_dir():items.append((module,"runtime/py-services/linux-x64-"+abi))
for kernel in ("codex","loop","opencode","dsh"):
    items.append((ROOT/"upstream"/kernel/"LICENSE", "licenses/"+kernel+"/LICENSE"))
for module in ("@deepseek-ai/dsh/lib/bin.js","@deepseek-ai/dsh-llm-pi-ai/package.json"):
    if not (dsh/module).is_file():
        raise FileNotFoundError(dsh/module)

# Pi 在 RPC 下仍会按需打开 wasm、主题和平台模块，不能仅复制单个 CLI bundle。
pi_required=['@earendil-works/pi-coding-agent/dist/bundle/cli.js',
             '@earendil-works/pi-coding-agent/dist/modes/rpc/rpc-mode.js',
             'quickjs-wasi/quickjs.wasm','@silvia-odwyer/photon-node/photon_rs_bg.wasm',
             '@earendil-works/pi-tui/native/'+('darwin/prebuilds/darwin-arm64/darwin-platform.node' if mac else 'linux/prebuilds/linux-x64/linux-platform-x11.node')]
for name in pi_required:
    if not (pi/name).is_file():raise FileNotFoundError(pi/name)
for source,_target in items:
    if not source.exists():raise FileNotFoundError(source)
if '--check' in sys.argv:
    print(json.dumps({'platform':platform,'source_trees':len(items),'pi_required':len(pi_required),'archive_written':False}))
    raise SystemExit(0)

def filter_entry(entry):
    parts = Path(entry.name).parts
    if any(p in (".bin",".git",".cache","__pycache__",".DS_Store",".package-lock.json") for p in parts) or entry.name.endswith((".map",".pyc")):
        return None
    if entry.issym() or entry.islnk():
        return None
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
    entry.mtime = 0
    if entry.isfile() and entry.name.endswith('/new-api/new-api'):
        entry.mode = 0o755
    return entry

archive = OUT/"cache"/f"kernels-{platform}.tgz"
tmp = archive.with_suffix(".partial")
with tmp.open("wb") as f:
    proc = subprocess.Popen(["gzip","-2"], stdin=subprocess.PIPE, stdout=f)
    try:
        with tarfile.open(fileobj=proc.stdin,mode="w|",dereference=False) as tar:
            for source, target in items:
                if not source.exists(): raise FileNotFoundError(source)
                tar.add(source, arcname=target, filter=filter_entry)
    finally:
        proc.stdin.close()
        if proc.wait(): raise RuntimeError("kernel archive compression failed")
if mac:
    inspect_archive(tmp)
os.replace(tmp,archive)
with archive.open("rb") as f:
    archive.with_suffix(".sha256").write_text(hashlib.file_digest(f,"sha256").hexdigest()+"\n")
print(platform, archive.stat().st_size)
