"""Start the packaged local service from a desktop launcher."""
import argparse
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
# -I excludes the script directory. Only add the bundled platform module.
sys.path.insert(0, str(HERE if (HERE/'host_platform.py').is_file() else HERE.parent/'backend/natsum-service'))
from host_platform import WINDOWS, EXE, TARGET, CODEX_TRIPLE, alive, data_root, lock_exclusive, claim_user_home

MAC = sys.platform == "darwin"
LOCATIONS = None
DATA = data_root()


def set_directories(install_location=None):
    global LOCATIONS, DATA
    if WINDOWS and (HERE / 'windows_locations.py').is_file():
        from windows_locations import layout
        LOCATIONS = (layout(Path(install_location), install=True) if install_location
                     else layout(HERE.parent))
        if LOCATIONS:
            DATA = LOCATIONS['runtime']
    DATA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if DATA.is_symlink() or (WINDOWS and DATA.is_junction()):
        raise ValueError("Natsum 数据目录不能是链接")


if __name__ != "__main__":
    set_directories()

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


def link_git_tools(staging):
    git = staging / 'runtime/deps/git'
    links = git / 'links.json'
    if not links.is_file():
        return
    for name, relative in json.loads(links.read_bytes()).items():
        dest, source = git / name, git / relative
        if (not source.is_file() or not source.resolve().is_relative_to(git.resolve()) or
                not dest.parent.resolve().is_relative_to(git.resolve()) or dest.exists() or
                '..' in Path(name).parts or '..' in Path(relative).parts):
            raise ValueError('Invalid private Git runtime link')
        dest.symlink_to(os.path.relpath(source, dest.parent))


def bundled_git_environment(git):
    """Resolve the relocated Git helpers without changing the system Git config."""
    prefix = git / 'ucrt64' if WINDOWS else git
    return {
        'NATSUM_GIT': str(git / ('cmd/git.exe' if WINDOWS else 'bin/git')),
        'GIT_EXEC_PATH': str(prefix / 'libexec/git-core'),
        'GIT_TEMPLATE_DIR': str(prefix / 'share/git-core/templates'),
    }


def configure_bundled_trust(env, root):
    """Supply Mozilla roots only to this app's children on an empty host."""
    if env.get('SSL_CERT_FILE') or env.get('SSL_CERT_DIR'):
        return
    import ssl
    if ssl.create_default_context().cert_store_stats()['x509_ca']:
        return
    # These files already ship in kernels.tgz. Pin the certifi 2026.11.20
    # RECORD and the platform Git archives' PEMs, never trust a workspace file.
    abi = 'cp%d%d' % sys.version_info[:2]
    candidates = (
        ('py-services/' + TARGET + '-' + abi + '/certifi/cacert.pem',
         'bb92c6ac31c92f4f553bffd6bf093db02c858c23e111b0b4df9bafa3fdbe00d1'),
        ('deps/git/ucrt64/etc/ssl/certs/ca-bundle.crt',
         '76055a37e6fbc802e2051bcb620210a915d112f4284a5e93fb2e68c7106398ba'),
        ('deps/git/ssl/cacert.pem',
         'e356a5219f234da64b8589947e3a6f1ed9fc0906358c8d354d804bf3c0ff2f12'),
    )
    runtime = root / 'runtime'
    for name, digest in candidates:
        pem = runtime / name
        try:
            if (not pem.is_file() or pem.is_symlink() or not pem.resolve().is_relative_to(runtime.resolve())
                    or pem.stat().st_size > 1024 * 1024 or hashlib.sha256(pem.read_bytes()).hexdigest() != digest):
                continue
            if ssl.create_default_context(cafile=str(pem)).cert_store_stats()['x509_ca']:
                env['SSL_CERT_FILE'] = str(pem)
                return
        except OSError:
            continue


def package_identity():
    digest = (HERE / "core.sha256").read_text().split()[0]
    kernel_digest = (HERE/"kernels.sha256").read_text().strip()
    if any(len(code) != 64 or any(c not in '0123456789abcdef' for c in code) for code in (digest, kernel_digest)):
        raise ValueError("Invalid Natsum release manifest")
    return digest, kernel_digest, hashlib.sha256((digest + kernel_digest).encode()).hexdigest()


def install_code(identity=None):
    digest, kernel_digest, version = identity or package_identity()
    # CreateProcess and some native helpers still need short paths. On Windows
    # the folder name is only a locator. Check the full identity before reuse.
    parent = DATA / "versions"
    if parent.is_symlink() or (WINDOWS and parent.is_junction()):
        raise ValueError("Natsum 版本目录不能是链接")
    target = parent / (version[:16] if WINDOWS else version)
    if target.is_symlink() or (WINDOWS and target.is_junction()):
        raise ValueError("Natsum 安装目录不能是链接")
    if target.is_dir():
        if WINDOWS:
            marker = target / ".natsum-runtime.json"
            if (marker.is_symlink() or not marker.is_file() or marker.stat().st_size > 1024
                    or json.loads(marker.read_bytes()) != {"version": version}):
                raise ValueError("Natsum 安装版本不匹配")
        return target
    parent.mkdir(exist_ok=True)
    archive = HERE / "core.zip"
    if hashlib.file_digest(archive.open("rb"), "sha256").hexdigest() != digest:
        raise ValueError("Natsum application archive is damaged")
    with tempfile.TemporaryDirectory(dir=target.parent) as temp:
        staging = Path("\\\\?\\" + str(Path(temp).resolve()) if WINDOWS else temp) / "code"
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
        workflow = staging / "node_modules/@zcode/dynamic-workflow"
        if WINDOWS:
            shutil.copytree(staging / "backend/natsum-workflow/vendor/dynamic-workflow", workflow)
        else:
            workflow.symlink_to("../../backend/natsum-workflow/vendor/dynamic-workflow", target_is_directory=True)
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
                bundle.extract(entry, staging, filter='data')
        if sys.platform == 'linux':
            link_linux_terminal(staging)
        if not WINDOWS:
            link_git_tools(staging)
        sys.path.insert(0,str(staging/"backend/natsum-service"))
        from kernel_install import destination, attach_windows
        claude = staging/"backend/natsum-claude"
        if WINDOWS:
            attach_windows(claude, DATA / "kernels")
            with (staging/".natsum-runtime.json").open("x", encoding="utf-8") as stream:
                json.dump({"version": version}, stream)
        else:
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
        return not alive(previous)
    except (OSError, OverflowError):
        pass
    return False


def start(workspace=None, desktop_pid=None):
    lock = (DATA / "launcher.lock").open("a+")
    lock_exclusive(lock)
    cfg_file = DATA / "desktop.json"
    cfg = json.loads(cfg_file.read_text()) if cfg_file.exists() else {}
    if not cfg.get('deeksuckPort') and not cfg.get('deeksuckBaseUrl'):
        cfg['deeksuckBaseUrl']='https://ai.iphone5.cn'
        descriptor=os.open(cfg_file,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(descriptor,'w') as stream:json.dump(cfg,stream,ensure_ascii=False,indent=2)
    identity = package_identity()
    root = install_code(identity)
    version = identity[2]
    selected = Path(workspace or cfg.get("workspace") or (Path.home() / "Natsum Workspace")).expanduser()
    selected.mkdir(parents=True, exist_ok=True)
    port = int(cfg.get("port", 5279))
    url = f"http://127.0.0.1:{port}"
    status = DATA / "process.json"
    if status.exists():
        try:
            previous = json.loads(status.read_text())
            if previous.get("url") == url and previous.get("version") == version:
                if not alive(previous["pid"]):
                    raise ProcessLookupError()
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
    # 旧客户端可能仍在写 WAL。正常交接前不能移动正在使用的会话文件。
    if status.exists():
        try:
            previous = json.loads(status.read_text())
            old = previous.get('pid') if isinstance(previous, dict) else None
            if alive(old):
                from urllib.parse import urlsplit
                address = urlsplit(previous.get('url', ''))
                if address.hostname == '127.0.0.1' and address.port:
                    probe = http.client.HTTPConnection("127.0.0.1", address.port, timeout=2)
                    try:
                        probe.connect()
                        raise RuntimeError("已有 Natsum 本机服务在运行，请等待旧版退出")
                    finally:
                        probe.close()
        except (OSError, ValueError, TypeError):
            pass
    personal = claim_user_home(DATA, LOCATIONS['data'] if LOCATIONS else None)
    if LOCATIONS:
        from windows_locations import attach_plugins
        attach_plugins(LOCATIONS)
    empty = DATA / "defaults.json"
    if not empty.exists(): empty.write_text("{}\n")
    catalog = DATA / "models.json"
    if not catalog.exists(): catalog.write_text('{"discover":true}\n')
    env = os.environ.copy()
    codex_platform = TARGET
    codex_triple = CODEX_TRIPLE
    rg_path=root/'backend/natsum-codex/node_modules'/('@openai/codex-'+codex_platform)/'vendor'/codex_triple/'codex-path'
    # Pi 原生 grep/find 复用随包工具，首个搜索无需另行联网下载。
    git = root / 'runtime/deps/git'
    private_bin = [HERE / "bin", root / 'runtime/deps/file-tools', rg_path, Path(sys.executable).parent]
    private_bin += [git/'cmd', git/'usr/bin'] if WINDOWS else [git/'bin']
    env['PATH'] = os.pathsep.join([*(str(p) for p in private_bin),
                                  *([] if WINDOWS else ['/opt/homebrew/bin', '/usr/local/bin']),
                                  env.get('PATH', os.defpath)])
    env['NATSUM_NODE'] = str(HERE / 'bin' / ('node' + EXE))
    if sys.platform=='darwin':
        env['NATSUM_MAC_CONTROL']=str(HERE/'bin/NatsumComputerControl')
    if git.is_dir():
        env.update(bundled_git_environment(git))
    configure_bundled_trust(env, root)
    env['PYTHONUTF8'] = '1'
    env['PYTHONIOENCODING'] = 'utf-8'
    if cfg.get("routingEvidence"):
        env["NATSUM_ROUTING_EVIDENCE"] = str(Path(cfg["routingEvidence"]).expanduser())
    env["NATSUM_KERNEL_HOME"] = str(DATA/"kernels")
    # Claude's proprietary runtime stays user-managed: nothing downloads at startup
    # and auto routing never triggers it. The bundled npm only runs when the user
    # explicitly selects the Claude kernel, which is the "download on first
    # selection" the kernel menu advertises.
    env["NATSUM_NPM_CLI"] = str(HERE/"lib/node_modules/npm/bin/npm-cli.js")
    env.pop("NATSUM_PLUGIN_ROOT", None)
    if LOCATIONS:
        env["NATSUM_PLUGIN_ROOT"] = str(LOCATIONS['plugins'])
    env["NATSUM_DATA_ROOT"] = str(personal)
    env["NATSUM_DESKTOP_ROOT"] = str(DATA)
    env["NATSUM_SERVICES_CONFIG"] = str(cfg_file)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Keep the bundled interpreter independent of shell/virtualenv settings.
    env.pop('PYTHONHOME', None)
    env.pop('PYTHONPATH', None)
    env['PYTHONNOUSERSITE'] = '1'
    command = [sys.executable, "-u", str(root/"backend/natsum-service/service.py"),
               "--workspace", str(selected), "--origin", url, "--port", str(port),
               "--frontend-dir", str(root/"frontend/gloom-app/natsum-web-dist"), "--enable-omlx",
               "--omlx-port", str(cfg.get("omlxPort",8000)), "--omlx-settings", str(cfg.get("omlxSettings",empty)),
               "--model-catalog", str(cfg.get("modelCatalog",catalog)), "--model-policy", str(cfg.get("modelPolicy",empty)),
               "--history-db", str(personal/"natsum.sqlite")]
    if cfg.get("deeksuckPort") or cfg.get("deeksuckBaseUrl"):
        command.extend(["--enable-deeksuck","--deeksuck-port",str(cfg.get("deeksuckPort",8800))])
    with (DATA/"desktop.log").open("ab") as log:
        proc = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                                start_new_session=not WINDOWS,
                                creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
        line = proc.stdout.readline()
        proc.stdout.close()
        if not line or json.loads(line).get("port") != port:
            if proc.poll() is None: proc.terminate()
            raise RuntimeError("Natsum 服务启动失败，请查看 "+str(DATA/"desktop.log"))
    record={"url":url,"pid":proc.pid,"workspace":str(selected.resolve()),"version":version}
    if desktop_pid and desktop_pid>1:record["desktopPid"]=desktop_pid
    record_process(status, record)
    return url,proc.pid,True

if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--electron-parent", action="store_true")
    parser.add_argument("--workspace")
    parser.add_argument("--prepare", action="store_true", help="Verify and expand application modules without running a service")
    parser.add_argument("--install-location")
    args=parser.parse_args()
    if args.install_location and not (WINDOWS and args.prepare):
        parser.error("Installation locations require Windows setup")
    set_directories(args.install_location)
    if args.prepare:
        with (DATA / "launcher.lock").open("a+") as lock:
            lock_exclusive(lock)
            install_code()
        raise SystemExit(0)
    url,pid,owner=start(args.workspace, os.getppid() if args.electron_parent else None)
    if args.open: webbrowser.open(url)
    result = {"url":url,"pid":pid,"owner":owner}
    if LOCATIONS:
        result.update(runtime=str(DATA), personal=str(LOCATIONS['data']), plugins=str(LOCATIONS['plugins']))
    print(json.dumps(result) if args.json else url,flush=True)
