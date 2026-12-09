"""Assemble the distributable web application and portable kernel modules from a built checkout."""
import hashlib
import json
import os
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1]
WEB=ROOT/"frontend/gloom-app"
MODULES=WEB/"node_modules"
OUT=ROOT/".release"
SKIP={".git","__pycache__","node_modules",".cache",".DS_Store","test","tests","fixtures","coverage"}
def dependencies(roots):
    seen=set()
    pending=[(MODULES,name) for name in roots]
    while pending:
        start,name=pending.pop()
        options=[start/name] if start==MODULES else [start/"node_modules"/name,*[d/"node_modules"/name for d in start.parents if MODULES in d.parents or d==WEB]]
        pkg=next((path for path in options if (path/"package.json").is_file()),None)
        if pkg is None: raise ValueError("Missing installed runtime dependency "+name)
        if pkg in seen: continue
        seen.add(pkg)
        manifest=json.loads((pkg/"package.json").read_text())
        pending += [(pkg,key) for key in manifest.get("dependencies",{}) if key not in manifest.get("optionalDependencies",{})]
        pending += [(pkg,key) for key in manifest.get("peerDependencies",{}) if (MODULES/key/"package.json").is_file()]
    return seen

def main():
    OUT.mkdir(exist_ok=True)
    files={}
    def tree(start, dest=None, exclude=()):
        if start.is_file():
            files[str(dest or start.relative_to(ROOT))]=start
            return
        for parent,dirs,names in os.walk(start):
            dirs[:]=[d for d in dirs if d not in SKIP and d not in exclude and not d.startswith(".")]
            for n in names:
                if n.startswith(".") or n.endswith((".map",".pyc",".tsbuildinfo")) or n.startswith("test_"): continue
                p=Path(parent)/n
                if p.is_file(): files[str((Path(dest)/p.relative_to(start)) if dest else p.relative_to(ROOT))]=p
    tree(WEB/"natsum-web-dist")
    tree(WEB/"package.json")
    tree(ROOT/"design", exclude=("__pycache__",))
    tree(ROOT/"backend/kernel_endpoint.py")
    for part in ("natsum-service","natsum-core/src","natsum-mcp","natsum-pi/dist","natsum-workflow","natsum-zcode"):
        tree(ROOT/"backend"/part)
    for part, names in {"codex":["run.mjs","package.json","package-lock.json"],"claude":["run.mjs","package.json","package-lock.json"],
                        "dsh":["runner.mjs","natsum.patch.yml"],"opencode":["runner.mjs","main.py"],"loop":["main.py"]}.items():
        for n in names: tree(ROOT/"backend"/("natsum-"+part)/n)
    tree(ROOT/"backend/natsum-claude/runtime")
    tree(ROOT/"backend/natsum-deeksuck")
    for kernel in ("pi","zcode","codex","claude","dsh","opencode","loop"): tree(ROOT/"backend"/("natsum-"+kernel)/"capabilities.json")
    for pkg in dependencies(["@modelcontextprotocol/sdk","ajv","typescript","yaml","zod"]):
        tree(pkg, Path("node_modules")/pkg.relative_to(MODULES))
    for p in [ROOT/"LICENSE",ROOT/"NOTICE.md",WEB/"LICENSE",WEB/"NOTICE.md",WEB/"THIRD-PARTY-NOTICES.md",ROOT/"backend/natsum-workflow/ZCODE-LICENSE", ROOT/"frontend/dumps-host/public/LICENSE-Dumps.txt", ROOT/"backend/natsum-pi/upstream/LICENSE"]:
        if p.is_file(): tree(p,Path("licenses")/p.relative_to(ROOT))
    assert (WEB/"natsum-web-dist/natsum.html").is_file() and (ROOT/"backend/natsum-pi/dist/main.mjs").is_file()
    with zipfile.ZipFile(OUT/"core.zip","w",compression=zipfile.ZIP_DEFLATED,compresslevel=4) as archive:
        for name,source in sorted(files.items()): archive.write(source,name)
    with (OUT/"core.zip").open("rb") as f: digest=hashlib.file_digest(f,"sha256").hexdigest()
    (OUT/"core.sha256").write_text(digest+"  core.zip\n")
    print(f"Packed {len(files)} application files")
if __name__=="__main__": main()
