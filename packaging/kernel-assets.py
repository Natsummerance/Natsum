"""Fetch the pinned Linux binaries for Linux amd64 and the WSL edition."""
import concurrent.futures, hashlib, base64, json, shutil, subprocess, tarfile, urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
cache=ROOT/".release/cache"
out=ROOT/".release/kernels/linux"
codex=json.loads((ROOT/"backend/natsum-codex/package-lock.json").read_text())["packages"]["node_modules/@openai/codex-linux-x64"]
items=[
 ("opencode","https://github.com/anomalyco/opencode/releases/download/v2.4.6/opencode-linux-x64.tar.gz","sha256","fea03236fe825c9fcdebe879dc227d88031580656769fb38742ccdd7cce90fa9","opencode"),
 ("loop","https://github.com/soketlabs/loop/releases/download/v0.7.1/loop-x86_64-unknown-linux-gnu.tar.gz","sha256","b989dac385f2326a5e76cc73c41db863e77d448df6c86af513de9bcee2484e30","loop"),
 ("codex",codex["resolved"],"sha512",base64.b64decode(codex["integrity"].split("-",1)[1]).hex(),"codex")]
def stage(item):
 name,url,alg,expected,exe=item
 archive=cache/(name+"-linux-kernel.tgz")
 if not archive.exists() or hashlib.file_digest(archive.open("rb"),alg).hexdigest()!=expected:
    subprocess.run(["curl","--proxy",urllib.request.getproxies().get("https","") if "github.com/" in url else "", "-fLsS","--retry","3","-o",str(archive),url],check=True)
 with archive.open("rb") as f: assert hashlib.file_digest(f,alg).hexdigest()==expected, name+" checksum mismatch"
 directory=out/name;directory.mkdir(parents=True,exist_ok=True)
 with tarfile.open(archive) as tar:
    if name=="codex":
        tar.extractall(directory,filter="data")
    else:
        member=next(m for m in tar if m.isfile() and Path(m.name).name==exe)
        with (directory/exe).open("wb") as sink:shutil.copyfileobj(tar.extractfile(member),sink)
        (directory/exe).chmod(0o755)
 print(name,flush=True)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:list(pool.map(stage,items))
