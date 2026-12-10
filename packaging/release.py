"""Build Mac arm64, Debian amd64 and Windows x64/WSL2 installers on macOS.
Requires Xcode command line tools, ImageMagick, MinGW-w64, portable CPython 3.13 and the official Node archives in .release/cache.
"""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tarfile
import zipfile
from core import ROOT, OUT
PKG=ROOT/"packaging"
CACHE=OUT/"cache"
RELEASE=OUT/"artifacts"
APP_VERSION=json.loads((ROOT/'backend/natsum-version.json').read_text())
VERSION=APP_VERSION['version']
NODE="24.22.3"

def call(*args,cwd=None):
    subprocess.run([str(x) for x in args],cwd=cwd,check=True)

def runtime(dest, platform):
    ext="tar.gz" if platform.startswith("darwin") else "tar.xz"
    name=f"node-v{NODE}-{platform}"
    path=CACHE/(name+"."+ext)
    sums={l.split()[1]:l.split()[0] for l in (CACHE/"SHASUMS256.txt").read_text().splitlines() if l.strip()}
    with path.open("rb") as file:
        if hashlib.file_digest(file,"sha256").hexdigest()!=sums[path.name]: raise ValueError("Node archive checksum mismatch")
    dest.mkdir(parents=True,exist_ok=True)
    (dest/"bin").mkdir(exist_ok=True)
    with tarfile.open(path) as t:
        for src,out in [("bin/node","bin/node"),("LICENSE","LICENSE-Node")]:
            with (dest/out).open("wb") as f: shutil.copyfileobj(t.extractfile(name+"/"+src),f)
        prefix = name+"/lib/node_modules/npm/"
        for member in t:
            if member.isfile() and member.name.startswith(prefix):
                out = dest/member.name[len(name)+1:]
                out.parent.mkdir(parents=True,exist_ok=True)
                with out.open("wb") as f: shutil.copyfileobj(t.extractfile(member),f)
    for source,name in [(f"kernels-{platform}.tgz","kernels.tgz"),(f"kernels-{platform}.sha256","kernels.sha256")]:
        shutil.copy2(CACHE/source,dest/name)
    (dest/"bin/node").chmod(0o755)
    for n in ["core.zip","core.sha256"]: shutil.copy2(OUT/n,dest/n)
    for n in ["desktop.py"]: shutil.copy2(PKG/n,dest/n)

def icon():
    source=ROOT/"frontend/gloom-app/packages/ui/src/assets/natsum-product-logo.svg"
    call("node",PKG/"render-logo.mjs")
    source=OUT/"logo-master.png"
    sizes=OUT/"Natsum.iconset"; sizes.mkdir(exist_ok=True)
    for size in (16,32,128,256,512):
        for scale in (1,2):
            suffix="@2x" if scale==2 else ""
            call("magick","-background","none",source,"-resize",f"{size*scale}x{size*scale}",sizes/f"icon_{size}x{size}{suffix}.png")
    call("iconutil","-c","icns",sizes,"-o",OUT/"Natsum.icns")
    call("magick",sizes/"icon_256x256.png","-define","icon:auto-resize=256,64,48,32,16",OUT/"Natsum.ico")

def mac(py):
    app=OUT/"Mac/Natsum.app"; c=app/"Contents"; res=c/"Resources"
    if app.is_symlink():raise ValueError('Release app staging must not be a symlink')
    if app.exists():shutil.rmtree(app)
    (c/"MacOS").mkdir(parents=True,exist_ok=True);runtime(res,"darwin-arm64")
    call("xcrun","swiftc","-O","-target","arm64-apple-macos13.0",PKG/"Mac.swift","-o",c/"MacOS/Natsum")
    py=Path(py).resolve()
    dst=res/"python";(dst/"bin").mkdir(parents=True,exist_ok=True)
    shutil.copy2(py/"bin/python3.13",dst/"bin/python3.13")
    for n in ["python3","python"]:
        link=dst/"bin"/n
        if not link.exists():link.symlink_to("python3.13")
    shutil.copytree(py/"lib",dst/"lib",dirs_exist_ok=True,symlinks=True,ignore=shutil.ignore_patterns("site-packages","__pycache__","pkgconfig","test","tests","*.a"))
    shutil.copy2(OUT/"Natsum.icns",res/"Natsum.icns")
    # 社区/反馈入口配置：Electron main 在 resourcesPath/config/default.json 读取。
    (res/"config").mkdir(parents=True,exist_ok=True)
    shutil.copy2(ROOT/"frontend/gloom-app/config/default.json",res/"config/default.json")
    (c/"Info.plist").write_bytes(plistlib.dumps(dict(CFBundleExecutable="Natsum",CFBundleName="Natsum",CFBundleDisplayName="Natsum",CFBundleIdentifier="io.github.natsummerance.natsum",CFBundleIconFile="Natsum",CFBundlePackageType="APPL",CFBundleShortVersionString=VERSION,CFBundleVersion=APP_VERSION['build'],LSMinimumSystemVersion="13.0",NSHighResolutionCapable=True,NSMicrophoneUsageDescription="仅在你主动使用语音输入时访问麦克风。",NSAppTransportSecurity={"NSAllowsLocalNetworking":True})))
    call("codesign","--force","--deep","--sign","-",app)
    target=RELEASE/f"Natsum-{VERSION}-macOS-arm64.dmg"
    link=app.parent/"Applications"
    if not link.is_symlink():link.symlink_to("/Applications")
    call("hdiutil","create","-ov","-quiet","-volname","Natsum","-format","UDZO","-srcfolder",app.parent,target)

def tar_bytes(directory):
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode="w:gz",compresslevel=4) as archive:
        for p in sorted(directory.rglob("*")):archive.add(p,arcname="./"+str(p.relative_to(directory)),recursive=False)
    return buf.getvalue()

def linux(shared):
    target=OUT/"deb"
    if target.exists():shutil.rmtree(target)
    payload=target/"data"; control=target/"control";control.mkdir(parents=True)
    shutil.copytree(shared,payload/"opt/natsum",copy_function=os.link)
    for d in ["usr/bin","usr/share/applications","usr/share/icons/hicolor/256x256/apps"]: (payload/d).mkdir(parents=True)
    exe=payload/"usr/bin/natsum";exe.write_text('#!/bin/sh\nexec python3 /opt/natsum/desktop.py --open "$@"\n');exe.chmod(0o755)
    (payload/"usr/share/applications/io.github.natsummerance.Natsum.desktop").write_text("[Desktop Entry]\nType=Application\nName=Natsum\nExec=natsum\nIcon=natsum\nCategories=Development;\nTerminal=false\n")
    shutil.copy2(OUT/"Natsum.iconset/icon_256x256.png",payload/"usr/share/icons/hicolor/256x256/apps/natsum.png")
    (control/"control").write_text("Package: natsum\nVersion: "+VERSION+"\nArchitecture: amd64\nMaintainer: Natsummerance <Natsummerance@users.noreply.github.com>\nDepends: python3 (>= 3.11), libc6 (>= 2.28), libstdc++6, xdg-utils\nSection: devel\nPriority: optional\nDescription: Natsum local coding-agent workbench\n")
    with (RELEASE/f"Natsum-{VERSION}-linux-amd64.deb").open("wb") as f:
        f.write(b"!<arch>\n")
        for name,raw in [("debian-binary",b"2.0\n"),("control.tar.gz",tar_bytes(control)),("data.tar.gz",tar_bytes(payload))]:
            f.write(f"{name+'/':16s}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(raw):<10}".encode()+b"`\n"+raw)
            if len(raw)%2:f.write(b"\n")

def windows(shared):
    win=OUT/"win";win.mkdir(exist_ok=True)
    with zipfile.ZipFile(win/"payload.zip","w",zipfile.ZIP_DEFLATED,compresslevel=3) as z:
        for p in shared.rglob("*"):
            if p.is_file():z.write(p,str(p.relative_to(shared)))
        z.write(PKG/"Windows.ps1","Windows.ps1");z.write(OUT/"Natsum.ico","Natsum.ico")
    shutil.copy2(OUT/"Natsum.ico",win/"icon.ico");shutil.copy2(PKG/"install-windows.ps1",win/"setup.ps1")
    (win/"installer.rc").write_text('1 ICON "icon.ico"\n2 RCDATA "payload.zip"\n3 RCDATA "setup.ps1"\n')
    call("x86_64-w64-mingw32-windres","installer.rc","-O","coff","-o","resource.o",cwd=win)
    call("x86_64-w64-mingw32-gcc","-Os","-s","-municode","-mwindows",PKG/"winsetup.c",win/"resource.o","-o",RELEASE/f"Natsum-{VERSION}-Windows-x64-Setup.exe")

if __name__=="__main__":
    RELEASE.mkdir(parents=True,exist_ok=True)
    if sys.argv[1]=="icons": icon()
    elif sys.argv[1]=="mac": mac(sys.argv[2])
    elif sys.argv[1]=="other":
        shared=OUT/"linux-runtime"
        if shared.is_symlink():raise ValueError('Release staging must not be a symlink')
        if shared.exists():shutil.rmtree(shared)
        runtime(shared,"linux-x64")
        linux(shared);windows(shared)

