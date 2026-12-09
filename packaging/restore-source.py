"""Restore the pinned ZCode checkout required by the development build."""
from pathlib import Path
import json
import subprocess
root=Path(__file__).resolve().parents[1]
lock=json.loads((root/"docs/upstream-lock.json").read_text())
row=next(s for s in lock["sources"] if s["id"]=="zcode")
repo=root/"upstream/zcode"
if not repo.exists():
    repo.parent.mkdir(parents=True,exist_ok=True)
    subprocess.run(["git","init",str(repo)],check=True)
    subprocess.run(["git","-C",str(repo),"remote","add","origin",row["origin"]],check=True)
if subprocess.run(["git","-C",str(repo),"status","--porcelain"],capture_output=True,text=True,check=True).stdout:
    raise SystemExit("Existing ZCode checkout has local changes.")
subprocess.run(["git","-C",str(repo),"fetch","--depth=1","origin",row["commit"]],check=True)
subprocess.run(["git","-C",str(repo),"checkout","--detach",row["commit"]],check=True)
