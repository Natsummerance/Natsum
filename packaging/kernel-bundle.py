"""Assemble platform-specific redistributable kernels from pinned build inputs."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tarfile
from core import ROOT, OUT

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
items = [
    (deps/"opencode/opencode" if mac else linux/"opencode/opencode", "runtime/deps/opencode/opencode"),
    (deps/f"loop/loop-{loop_triple}/loop" if mac else linux/"loop/loop", f"runtime/deps/loop/loop-{loop_triple}/loop"),
    ((ROOT/codex_dir if mac else linux/"codex/package")/"vendor"/codex_triple, f"{codex_dir}/vendor/{codex_triple}"),
    (dsh, "backend/natsum-dsh/node_modules"),
    (OUT/"cache"/("new-api-darwin" if mac else "new-api-linux"),"runtime/deps/new-api/new-api"),
    (ROOT/"runtime/py-services"/("darwin-arm64-cp313" if mac else "linux-x64-cp311"),"runtime/py-services/"+("darwin-arm64-cp313" if mac else "linux-x64-cp311")),
]
addon = "@deepseek-ai/node-addon-system-" + platform
if not (dsh/addon/"package.json").is_file() and mac:
    items.append((ROOT/"backend/natsum-dsh/node_modules"/addon, "backend/natsum-dsh/node_modules/"+addon))
if not mac:
    for abi in ("cp312","cp313","cp314"):
        module=ROOT/"runtime/py-services"/("linux-x64-"+abi)
        if module.is_dir():items.append((module,"runtime/py-services/linux-x64-"+abi))
for kernel in ("codex","loop","opencode","dsh"):
    items.append((ROOT/"upstream"/kernel/"LICENSE", "licenses/"+kernel+"/LICENSE"))
for module in ("@deepseek-ai/dsh/lib/bin.js","@deepseek-ai/dsh-llm-pi-ai/package.json"):
    if not (dsh/module).is_file():
        raise FileNotFoundError(dsh/module)

def filter_entry(entry):
    parts = Path(entry.name).parts
    if any(p in (".bin",".git",".cache","__pycache__",".DS_Store",".package-lock.json") for p in parts) or entry.name.endswith((".map",".pyc")):
        return None
    if entry.issym() or entry.islnk():
        return None
    entry.uid = entry.gid = 0
    entry.uname = entry.gname = ""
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
os.replace(tmp,archive)
with archive.open("rb") as f:
    archive.with_suffix(".sha256").write_text(hashlib.file_digest(f,"sha256").hexdigest()+"\n")
print(platform, archive.stat().st_size)
