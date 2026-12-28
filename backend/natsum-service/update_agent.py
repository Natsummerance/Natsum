"""macOS updates for the installed desktop only. Never quit a running app."""
import ctypes
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile

LABEL = "com.natsum.update-agent"
APP = Path("/Applications/Natsum.app")
BUNDLE = "io.github.natsummerance.natsum"
PYTHON = "Contents/Resources/python/bin/python3.13"
SERVICE = "backend/natsum-service"
SCRIPT = "mac-update-agent.sh"
REPO = "Natsummerance/Natsum"
RELEASES = f"https://github.com/{REPO}/releases"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MIRROR = "https://ai.iphone5.cn"
MIRROR_CATALOG = MIRROR + "/api/natsum/downloads"
ARCHITECTURES = {"arm64": "arm64", "x86_64": "x64"}
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}")


def _installed_root():
    if sys.platform != "darwin" or os.uname().machine not in ARCHITECTURES or os.getuid() == 0:
        return None
    import pwd
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    if (Path.home() != home or APP.resolve() != APP
            or Path(sys.executable).resolve() != APP / PYTHON):
        return None
    root = home / "Library/Application Support/Natsum"
    if root.resolve() != root or not root.is_dir() or root.stat().st_uid != os.getuid():
        return None
    return root


def _command(args, timeout=90):
    return subprocess.run(args, capture_output=True, check=True, timeout=timeout,
                          stdin=subprocess.DEVNULL).stdout


def _write(path, payload, mode):
    if path.is_symlink():
        raise ValueError("Invalid agent path")
    if path.is_file() and path.read_bytes() == payload:
        if path.stat().st_mode & 0o777 != mode:
            path.chmod(mode)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            temp.chmod(mode)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def _version(value):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError("Invalid release version")
    return tuple(map(int, value.split(".")))


def _signature(app):
    machine = os.uname().machine
    if machine not in ARCHITECTURES:
        raise ValueError("Unsupported macOS architecture")
    _command(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--architecture", machine, app])


def _bundle(app):
    entries = (app / PYTHON, app / "Contents/MacOS/Natsum")
    if app.resolve() != app or not all(p.is_file() and os.access(p, os.X_OK) for p in entries):
        raise ValueError("Invalid application directory")
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if (info.get("CFBundleIdentifier") != BUNDLE or info.get("CFBundlePackageType") != "APPL"
            or info.get("CFBundleExecutable") != "Natsum"):
        raise ValueError("Unexpected application identity")
    version = info["CFBundleShortVersionString"]
    _version(version)
    build = info["CFBundleVersion"]
    if not isinstance(build, str) or not re.fullmatch("[0-9]{1,10}", build):
        raise ValueError("Invalid application build")
    return version, int(build)


def _runtime(res):
    hashes = [(res / f"{name}.sha256").read_text().split()[0] for name in ("core", "kernels")]
    if not all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes):
        raise ValueError("Invalid runtime identity")
    return hashlib.sha256("".join(hashes).encode()).hexdigest()


def ensure_update_agent(data_root):
    """Ignore source checkouts, test homes, portable copies and stale services."""
    root = _installed_root()
    if (not root or not data_root or Path(data_root) not in (root, Path.home() / ".natsum")
            or os.environ.get("NATSUM_DATA_ROOT") != str(data_root)
            or os.environ.get("NATSUM_DESKTOP_ROOT", str(data_root)) != str(root)
            or os.environ.get("NATSUM_SERVICES_CONFIG") != str(root / "desktop.json")):
        return
    res = APP / "Contents/Resources"
    source = root / "versions" / _runtime(res) / SERVICE
    if (Path(__file__).resolve() != source / "update_agent.py"
            or Path(sys.argv[0]).resolve() != source / "service.py"):
        return
    _bundle(APP)
    _signature(APP)
    with zipfile.ZipFile(res / "core.zip") as archive:
        if archive.read(f"{SERVICE}/update_agent.py") != Path(__file__).read_bytes():
            return
        script = archive.read(f"{SERVICE}/{SCRIPT}")
    updates = root / "updates"
    agents = Path.home() / "Library/LaunchAgents"
    for target in (updates, agents):
        if target.resolve() != target:
            return
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    _write(updates / SCRIPT, script, 0o700)
    plist = agents / (LABEL + ".plist")
    body = {
        "Label": LABEL,
        "ProgramArguments": ["/bin/sh", str(updates / SCRIPT)],
        "RunAtLoad": True,
        "StartCalendarInterval": {"Hour": 4, "Minute": 0},
        "StandardOutPath": str(updates / "agent.log"),
        "StandardErrorPath": str(updates / "agent.err"),
    }
    _write(plist, plistlib.dumps(body), 0o600)
    domain = f"gui/{os.getuid()}"
    try:
        _command(["/bin/launchctl", "bootstrap", domain, plist], timeout=5)
    except subprocess.CalledProcessError:
        # 桌面已有一次静默检查。已注册的代理下次定时运行时读取新脚本，无需每次启动再唤醒。
        _command(["/bin/launchctl", "print", f"{domain}/{LABEL}"], timeout=5)


def _download(url, path, limit):
    metadata = limit <= 2 * 1024**2
    _command(["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--location",
              "--proto", "=https", "--proto-redir", "=https", "--connect-timeout", "15",
              "--max-time", "20" if metadata else "1800", "--retry", "0" if metadata else "2",
              "--max-filesize", str(limit), "--output", path, url], timeout=30 if metadata else 3700)
    if not 0 < path.stat().st_size <= limit:
        raise ValueError("Invalid download size")


def _release(metadata, installed, architecture="arm64"):
    tag = metadata["tag_name"]
    if (not isinstance(tag, str) or not tag.startswith("v")
            or metadata.get("draft") is not False or metadata.get("prerelease") is not False
            or metadata.get("html_url") != f"{RELEASES}/tag/{tag}"):
        raise ValueError("Expected a stable official release")
    version = tag[1:]
    if _version(version) <= _version(installed):
        return None
    filename = f"Natsum-{version}-macOS-{architecture}.dmg"
    assets = {}
    for name in ("SHA256SUMS.txt", filename):
        rows = [item for item in metadata["assets"] if item.get("name") == name]
        url = f"{RELEASES}/download/{tag}/{name}"
        if (len(rows) != 1 or rows[0].get("state") != "uploaded"
                or rows[0].get("browser_download_url") != url):
            raise ValueError("Incomplete release assets")
        assets[name] = {key: rows[0].get(key) for key in ("browser_download_url", "size", "digest")}
    return version, filename, assets


def _mirror_release(metadata, installed):
    if (not isinstance(metadata, dict) or metadata.get("repository_url") != f"https://github.com/{REPO}"
            or metadata.get("releases_url") != RELEASES or not isinstance(metadata.get("assets"), list)):
        raise ValueError("Unexpected Natsum mirror")
    suffix = "-macOS-" + ARCHITECTURES[os.uname().machine] + ".dmg"
    rows = [item for item in metadata["assets"] if isinstance(item, dict)
            and isinstance(item.get("name"), str) and item["name"].endswith(suffix)]
    if len(rows) != 1:
        raise ValueError("Missing or ambiguous macOS target")
    row = rows[0]
    version = row.get("version")
    if _version(version) <= _version(installed):
        return None
    name = f"Natsum-{version}{suffix}"
    official = f"{RELEASES}/download/v{version}/{name}"
    path = f"/downloads/natsum/{name}"
    if (row.get("name") != name or row.get("github_url") != official or row.get("mirror_url") != path
            or type(row.get("bytes")) is not int or not 0 < row["bytes"] <= 4 * 1024**3
            or not isinstance(row.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
        raise ValueError("Unexpected mirror asset")
    return version, name, {name: {"size": row["bytes"], "digest": "sha256:" + row["sha256"],
                                "mirror": MIRROR + path, "browser_download_url": official}}


def _latest(work, installed):
    metadata = work / "release.json"
    try:
        _download(LATEST, metadata, 2 * 1024**2)
    except (subprocess.SubprocessError, OSError):
        # 匿名 GitHub API 配额按公网地址共享。国内目录只提供发现与下载，
        # 自动替换仍必须独立取得同一 GitHub 正式版本的清单，并通过签名检查。
        _download(MIRROR_CATALOG, metadata, 2 * 1024**2)
        return _mirror_release(json.loads(metadata.read_bytes()), installed)
    return _release(json.loads(metadata.read_bytes()), installed, ARCHITECTURES[os.uname().machine])


def _checksum(manifest, filename):
    fields = (line.split() for line in manifest.splitlines())
    matches = [row for row in fields if row and row[-1] in (filename, "*"+filename)]
    if len(matches) != 1 or len(matches[0]) != 2 or not re.fullmatch("[0-9a-fA-F]{64}", matches[0][0]):
        raise ValueError("Missing or ambiguous official checksum")
    return matches[0][0].lower()


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _artifact(work, filename, assets, cached=None):
    def fetch(name, limit):
        row = assets[name]
        size = row.get("size")
        if type(size) is not int or not 0 < size <= limit:
            raise ValueError("Invalid release asset size")
        path = work / name
        if row.get("mirror"):
            try:
                _download(row["mirror"], path, size)
            except (subprocess.SubprocessError, OSError):
                _download(row["browser_download_url"], path, size)
        else:
            _download(row["browser_download_url"], path, size)
        if path.stat().st_size != size:
            raise ValueError("Truncated release asset")
        digest = _digest(path)
        if row.get("digest") and row["digest"] != "sha256:"+digest:
            raise ValueError("GitHub digest mismatch")
        return path, digest

    if "SHA256SUMS.txt" in assets:
        sums, _ = fetch("SHA256SUMS.txt", 512 * 1024)
    else:
        sums = work / "SHA256SUMS.txt"
        _download(assets[filename]["browser_download_url"].rsplit("/", 1)[0] + "/SHA256SUMS.txt",
                  sums, 512 * 1024)
    expected = _checksum(sums.read_text(), filename)
    row = assets[filename]
    if row.get("digest") and row["digest"] != "sha256:" + expected:
        raise ValueError("Release digest and checksum disagree")
    # 只复用桌面已完整下载的同名文件。复制到本轮私有目录后再次校验，
    # 不从外部缓存路径挂载，也不信任可变的本机已验证标记。
    if (cached and cached.resolve() == cached and cached.is_file() and cached.stat().st_nlink == 1
            and cached.stat().st_uid == os.getuid() and cached.stat().st_size == row["size"]
            and 0 < row["size"] <= 4 * 1024**3):
        image = work / filename
        shutil.copyfile(cached, image)
        if _digest(image) == expected:
            return image
    image, actual = fetch(filename, 4 * 1024**3)
    if actual != expected:
        raise ValueError("Disk image checksum mismatch")
    return image


def _verify(app, version):
    actual, build = _bundle(app)
    if actual != version:
        raise ValueError("Package does not match the release tag")
    _signature(app)
    res = app / "Contents/Resources"
    with zipfile.ZipFile(res / "core.zip") as archive:
        core = json.loads(archive.read("backend/natsum-version.json"))
        if core["version"] != version or str(core["build"]) != str(build):
            raise ValueError("Application and runtime versions differ")
    for name, suffix in (("core", "zip"), ("kernels", "tgz")):
        if _digest(res / f"{name}.{suffix}") != (res / f"{name}.sha256").read_text().split()[0]:
            raise ValueError("Runtime archive damaged")
    return build


def _running(root):
    tracked = root / "process.json"
    record = json.loads(tracked.read_bytes()) if tracked.exists() else {}
    pids = (record.get("pid"), record.get("desktopPid"))
    listing = _command(["/bin/ps", "-axo", "pid=,comm="]).decode(errors="replace")
    for line in listing.splitlines():
        pid, command = line.split(maxsplit=1)
        if int(pid) == os.getpid():
            continue
        if int(pid) in pids or command.startswith(str(APP)+"/"):
            return True
    return False


def _swap(left, right):
    # Darwin RENAME_SWAP atomically exchanges existing paths on one volume.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(left), os.fsencode(right), 0x00000002) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _install(root, image, version, previous):
    import fcntl
    # Keep the mount separate from both trees that may be removed recursively.
    mount = None
    stage = Path(tempfile.mkdtemp(dir=APP.parent, prefix=".Natsum-update-"))
    candidate = stage / APP.name
    holds_original = False
    try:
        mount = Path(tempfile.mkdtemp(dir=root / "updates", prefix="volume-"))
        try:
            _command(["/usr/bin/hdiutil", "attach", "-readonly", "-nobrowse", "-noautoopen",
                      "-mountpoint", mount, image])
            if not mount.is_mount() or (mount / APP.name).is_symlink():
                raise ValueError("Missing application on the expected volume")
            _command(["/usr/bin/ditto", mount / APP.name, candidate], timeout=600)
        finally:
            if mount.is_mount():
                _command(["/usr/bin/hdiutil", "detach", mount, "-quiet"])
        build = _verify(candidate, version)
        if build <= previous[1]:
            raise ValueError("Update must increase the build number")
        with (root / "launcher.lock").open("a+") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            if _bundle(APP) != previous or _running(root):
                return False
            _swap(APP, candidate)
            holds_original = True
            try:
                _verify(APP, version)
            except BaseException:
                _swap(APP, candidate)
                holds_original = False
                raise
            holds_original = False
            return True
    finally:
        if not holds_original:
            shutil.rmtree(stage)
        if mount is not None and mount.exists() and not mount.is_mount():
            mount.rmdir()


def _automatic(root, version=None):
    # Gloom 的 settingService 经 Natsum 的本地设置接口落到 workspace_preferences。
    # 只查本机启动工作区的两个更新字段，不读取会话、账号或其他偏好。
    path, record = root / "natsum.sqlite", root / "process.json"
    if root==Path.home()/"Library/Application Support/Natsum" and not path.exists():
        path=Path.home()/".natsum/natsum.sqlite"
    try:
        if any(not file.is_file() or file.resolve() != file or file.stat().st_uid != os.getuid()
               for file in (path, record)):
            return False
        workspace = json.loads(record.read_bytes())["workspace"]
        if not isinstance(workspace, str) or not os.path.isabs(workspace):
            return False
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            row = db.execute("""
                SELECT json_type(body, '$."gloom.autoDownloadAndInstallUpdates"'),
                       json_extract(body, '$."gloom.skippedElectronUpdateVersions".stable')
                  FROM workspace_preferences WHERE workspace = ?
            """, (workspace,)).fetchone()
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        return False
    return bool(row and row[0] == "true" and (version is None or row[1] != version))


def run():
    root = _installed_root()
    if not root or Path(__file__) != APP / "Contents/Resources/core.zip" / SERVICE / "update_agent.py":
        return
    if (root / "updates").is_symlink() or _running(root) or not _automatic(root):
        return
    previous = _bundle(APP)
    with tempfile.TemporaryDirectory(dir=root / "updates", prefix="release-") as directory:
        work = Path(directory)
        release = _latest(work, previous[0])
        if not release:
            return
        version, filename, assets = release
        if _running(root) or not _automatic(root, version):
            return
        image = _artifact(work, filename, assets, root / "updates/installers" / filename)
        if _running(root) or not _automatic(root, version):
            return
        if _install(root, image, version, previous):
            print(f"Natsum {version} installed")
