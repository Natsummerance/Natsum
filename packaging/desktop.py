"""Start the packaged local service from a desktop launcher."""
import argparse
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import webbrowser
import zipfile

HERE = Path(__file__).resolve().parent
MAC = sys.platform == "darwin"
DATA = (Path.home() / "Library/Application Support/Natsum" if MAC else
        Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "Natsum")
DATA.mkdir(parents=True, exist_ok=True, mode=0o700)

def link_linux_terminal(staging):
    # Gloom resolves from its frontend package. Reuse the *whole* matching
    # Linux node-pty package from the locked DSH tree, never mix native ABIs.
    pty = staging / 'backend/natsum-dsh/node_modules/node-pty'
    required = ('package.json', 'lib/index.js', 'prebuilds/linux-x64/pty.node')
    if not all((pty / name).is_file() for name in required):
        raise ValueError('Linux terminal runtime is incomplete')
    target = staging / 'frontend/gloom-app/node_modules/node-pty'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(os.path.relpath(pty, target.parent), target_is_directory=True)


def install_code():
    digest = (HERE / "core.sha256").read_text().split()[0]
    kernel_digest = (HERE/"kernels.sha256").read_text().strip()
    target = DATA / "versions" / hashlib.sha256((digest + kernel_digest).encode()).hexdigest()
    if target.is_dir():
        return target
    target.parent.mkdir(exist_ok=True)
    archive = HERE / "core.zip"
    if hashlib.file_digest(archive.open("rb"), "sha256").hexdigest() != digest:
        raise ValueError("Natsum application archive is damaged")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staging = Path(temp) / "code"
        with zipfile.ZipFile(archive) as z:
            z.extractall(staging)
            # ZipFile does not restore Unix executable bits. The native PTY
            # spawn-helper and packaged CLI launchers require them on macOS.
            for member in z.infolist():
                if not member.is_dir() and (member.external_attr >> 16) & 0o111:
                    executable = (staging / member.filename).resolve()
                    if not executable.is_relative_to(staging.resolve()):
                        raise ValueError('Invalid application archive entry')
                    executable.chmod(0o755)
        (staging / "node_modules/@zcode").mkdir(exist_ok=True)
        (staging / "node_modules/@zcode/dynamic-workflow").symlink_to("../../backend/natsum-workflow/vendor/dynamic-workflow", target_is_directory=True)
        kernel_archive = HERE/"kernels.tgz"
        with kernel_archive.open("rb") as stream:
            if hashlib.file_digest(stream,"sha256").hexdigest() != kernel_digest:
                raise ValueError("Natsum kernel archive is damaged")
        # Archives contain only regular files and directories. Never extract links or special files.
        with tarfile.open(kernel_archive) as bundle:
            for entry in bundle:
                if (not (entry.isfile() or entry.isdir()) or Path(entry.name).is_absolute()
                        or ".." in Path(entry.name).parts):
                    raise ValueError("Invalid kernel archive entry")
                bundle.extract(entry,staging)
        if sys.platform == 'linux':
            link_linux_terminal(staging)
        sys.path.insert(0,str(staging/"backend/natsum-service"))
        from kernel_install import destination
        claude = staging/"backend/natsum-claude"
        (claude/"node_modules").symlink_to(destination(DATA/"kernels",claude/"runtime")/"node_modules",target_is_directory=True)
        staging.rename(target)
    return target

def record_process(path, record):
    # The launcher lock covers both the hand-off and the PID update. Readers
    # (including the newly attached Electron process) see a complete document.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            json.dump(record, stream)
            stream.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def reclaim_desktop(record, parent):
    # Only a previous packaged desktop owner can hand its detached worker to
    # the next window. Never claim a CLI worker or a second, still-live window.
    previous = record.get("desktopPid")
    if not parent or parent <= 1 or type(previous) is not int or previous <= 1:
        return False
    try:
        os.kill(previous, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        pass
    return False


def start(workspace=None, desktop_pid=None):
    lock = (DATA / "launcher.lock").open("a+")
    fcntl.flock(lock, fcntl.LOCK_EX)
    cfg_file = DATA / "desktop.json"
    cfg = json.loads(cfg_file.read_text()) if cfg_file.exists() else {}
    if not cfg.get('deeksuckPort') and not cfg.get('deeksuckBaseUrl'):
        cfg['deeksuckBaseUrl']='https://ai.iphone5.cn'
        descriptor=os.open(cfg_file,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(descriptor,'w') as stream:json.dump(cfg,stream,ensure_ascii=False,indent=2)
    root = install_code()
    selected = Path(workspace or cfg.get("workspace") or (Path.home() / "Natsum Workspace")).expanduser()
    selected.mkdir(parents=True, exist_ok=True)
    port = int(cfg.get("port", 5279))
    url = f"http://127.0.0.1:{port}"
    status = DATA / "process.json"
    if status.exists():
        try:
            previous = json.loads(status.read_text())
            if previous.get("url") == url and previous.get("version") == root.name:
                os.kill(previous["pid"], 0)
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                try:
                    connection.request("POST", "/natsum-files/v1/workspace/info", "{}", {"Origin": url, "Content-Type":"application/json"})
                    reply = connection.getresponse()
                    if reply.status == 200 and json.load(reply)["value"]["root"] == str(selected.resolve()):
                        if previous.get("workspace")==str(selected.resolve()) and reclaim_desktop(previous, desktop_pid):
                            record_process(status, {**previous,"desktopPid":desktop_pid})
                            return url, previous["pid"], True
                        return url, previous["pid"], False
                finally:
                    connection.close()
        except (OSError, ValueError, KeyError):
            pass
    empty = DATA / "defaults.json"
    if not empty.exists(): empty.write_text("{}\n")
    catalog = DATA / "models.json"
    if not catalog.exists(): catalog.write_text('{"discover":true}\n')
    env = os.environ.copy()
    codex_platform='darwin-arm64' if MAC else 'linux-x64'
    codex_triple='aarch64-apple-darwin' if MAC else 'x86_64-unknown-linux-musl'
    rg_path=root/'backend/natsum-codex/node_modules'/('@openai/codex-'+codex_platform)/'vendor'/codex_triple/'codex-path'
    # Pi 原生 grep/find 复用随包工具，首个搜索无需另行联网下载。
    env["PATH"] = os.pathsep.join([str(HERE/"bin"), str(root/'runtime/deps/file-tools'), str(rg_path), str(Path(sys.executable).parent), "/opt/homebrew/bin", "/usr/local/bin", env.get("PATH","/usr/bin:/bin")])
    if cfg.get("routingEvidence"):
        env["NATSUM_ROUTING_EVIDENCE"] = str(Path(cfg["routingEvidence"]).expanduser())
    env["NATSUM_KERNEL_HOME"] = str(DATA/"kernels")
    # Claude's proprietary runtime stays user-managed: nothing downloads at startup
    # and auto routing never triggers it. The bundled npm only runs when the user
    # explicitly selects the Claude kernel, which is the "download on first
    # selection" the kernel menu advertises.
    env["NATSUM_NPM_CLI"] = str(HERE/"lib/node_modules/npm/bin/npm-cli.js")
    env["NATSUM_DATA_ROOT"] = str(DATA)
    env["NATSUM_SERVICES_CONFIG"] = str(cfg_file)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if MAC:
        # Keep the bundled interpreter independent of shell/virtualenv settings.
        # The service needs its script directory, so -I would break local imports.
        env.pop('PYTHONHOME', None)
        env.pop('PYTHONPATH', None)
        env['PYTHONNOUSERSITE'] = '1'
    command = [sys.executable, "-u", str(root/"backend/natsum-service/service.py"),
               "--workspace", str(selected), "--origin", url, "--port", str(port),
               "--frontend-dir", str(root/"frontend/gloom-app/natsum-web-dist"), "--enable-omlx",
               "--omlx-port", str(cfg.get("omlxPort",8000)), "--omlx-settings", str(cfg.get("omlxSettings",empty)),
               "--model-catalog", str(cfg.get("modelCatalog",catalog)), "--model-policy", str(cfg.get("modelPolicy",empty)),
               "--history-db", str(DATA/"natsum.sqlite")]
    if cfg.get("deeksuckPort") or cfg.get("deeksuckBaseUrl"):
        command.extend(["--enable-deeksuck","--deeksuck-port",str(cfg.get("deeksuckPort",8800))])
    with (DATA/"desktop.log").open("ab") as log:
        proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log, start_new_session=True)
        line = proc.stdout.readline()
        proc.stdout.close()
        if not line or json.loads(line).get("port") != port:
            if proc.poll() is None: proc.terminate()
            raise RuntimeError("Natsum 服务启动失败，请查看 "+str(DATA/"desktop.log"))
    record={"url":url,"pid":proc.pid,"workspace":str(selected.resolve()),"version":root.name}
    if desktop_pid and desktop_pid>1:record["desktopPid"]=desktop_pid
    record_process(status, record)
    return url,proc.pid,True

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--electron-parent", action="store_true")
    parser.add_argument("--workspace")
    args=parser.parse_args()
    url,pid,owner=start(args.workspace, os.getppid() if args.electron_parent else None)
    if args.open: webbrowser.open(url)
    print(json.dumps({"url":url,"pid":pid,"owner":owner}) if args.json else url,flush=True)
