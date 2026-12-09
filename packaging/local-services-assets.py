"""Build the bundled account services from the exact corresponding source.
Pass the extracted local-services-source Release asset as --new-api-source.
No account data, passwords or model weights are part of these assets.
"""
import argparse,hashlib,json,os,platform,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
parser=argparse.ArgumentParser()
parser.add_argument("--new-api-source",type=Path,required=True)
parser.add_argument("--go",default="go")
parser.add_argument("--platform",choices=["darwin-arm64","linux-x64"],required=True)
args=parser.parse_args()
source=args.new_api_source.resolve(strict=True)
receipt=json.loads((ROOT/"backend/natsum-deeksuck/new-api-source.json").read_text())
for name,digest in receipt["files"].items():
    actual=hashlib.sha256((source/name).read_bytes()).hexdigest()
    if actual!=digest:raise ValueError("Corresponding source mismatch: "+name)
osname,arch=("darwin","arm64") if args.platform=="darwin-arm64" else ("linux","amd64")
cache=ROOT/".release/cache";cache.mkdir(parents=True,exist_ok=True)
# Keep Go's workspace, dependency and build caches inside this build's cache.
# A plain go build otherwise creates ~/go even when the SDK lives elsewhere.
go_cache=cache/"go"
for name in ("workspace","mod","build","tmp"):(go_cache/name).mkdir(parents=True,exist_ok=True)
go_env={**os.environ,"GOOS":osname,"GOARCH":arch,"CGO_ENABLED":"0"}
for name,folder in {"GOPATH":"workspace","GOMODCACHE":"mod","GOCACHE":"build","GOTMPDIR":"tmp"}.items():
    go_env.setdefault(name,str(go_cache/folder))
subprocess.run([args.go,"build","-p=2","-trimpath","-mod=readonly","-buildvcs=false","-ldflags","-s -w","-o",str(cache/("new-api-darwin" if osname=="darwin" else "new-api-linux")),"."],
    cwd=source,env=go_env,check=True)
base=[sys.executable,"-m","pip","install","--only-binary=:all:","--no-compile","--disable-pip-version-check"]
deps=ROOT/"runtime/py-services"
if osname=="darwin":
    subprocess.run([*base,"--target",str(deps/"darwin-arm64-cp313"),"--python-version","3.13","--platform","macosx_11_0_arm64","--implementation","cp","--abi","cp313","-r",str(ROOT/"packaging/local-services-requirements.txt")],check=True)
else:
    for version in ("3.11","3.12","3.13","3.14"):
        abi="cp"+version.replace(".","")
        command=[*base,"--target",str(deps/("linux-x64-"+abi)),"--python-version",version,"--platform","manylinux_2_17_x86_64","--implementation","cp","--abi",abi]
        command+=["-r",str(ROOT/"packaging/local-services-requirements.txt")] if version=="3.11" else ["--no-deps","pydantic-core==2.41.5"]
        subprocess.run(command,check=True)

