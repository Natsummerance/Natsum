"""Install the locked official Claude SDK into Natsum's private kernel cache."""
from host_platform import EXE, WINDOWS, TARGET as PLATFORM, lock_exclusive
import hashlib
from http.client import HTTPException
import kernel_archive
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from omlx import ModelError

MANIFEST = Path(__file__).resolve().parents[1] / "natsum-claude/runtime"
BINARY = Path("node_modules/@anthropic-ai") / ("claude-agent-sdk-" + PLATFORM) / ("claude" + EXE)

def available(kernel):
    return (kernel == "claude" and bool(os.environ.get("NATSUM_KERNEL_HOME"))
            and Path(os.environ.get("NATSUM_NPM_CLI", "")).is_file()
            and (MANIFEST / "package-lock.json").is_file())

def destination(home, manifest):
    digest = hashlib.sha256((manifest/"package-lock.json").read_bytes()).hexdigest()[:16]
    return Path(home) / ("claude-" + PLATFORM + "-" + digest)

def attach_windows(claude, home):
    """Connect an installed SDK without symlink privileges or Developer Mode."""
    if not WINDOWS:
        return
    dest = destination(home, claude / 'runtime')
    if not (dest / BINARY).is_file():
        return
    import _winapi
    link = claude / 'node_modules'
    source = (dest / 'node_modules').resolve(strict=True)
    if not source.is_relative_to(Path(home).resolve(strict=True)):
        raise ValueError('Claude SDK path is outside the private cache')
    if not link.exists():
        _winapi.CreateJunction(str(source), str(link))
    if not link.is_junction() or link.resolve(strict=True) != source:
        raise ValueError('Claude SDK link does not match its locked version')


def prepare(kernel):
    if not available(kernel):
        raise ModelError(409, "kernel_unavailable", "该内核没有可用的安装源")
    home = Path(os.environ["NATSUM_KERNEL_HOME"])
    dest = destination(home, MANIFEST)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (home/"claude-install.lock").open("a+") as lock:
        lock_exclusive(lock)
        if (dest/BINARY).is_file():
            attach_windows(MANIFEST.parent, home)
            return
        try:
            with tempfile.TemporaryDirectory(dir=home) as temp:
                stage = Path(temp)/"runtime"
                stage.mkdir()
                for name in ("package.json", "package-lock.json"):
                    shutil.copyfile(MANIFEST/name,stage/name)
                cli = Path(os.environ["NATSUM_NPM_CLI"])
                node = cli.parents[4] / "bin" / ("node" + EXE)
                env = {k:v for k,v in os.environ.items() if k.lower() in
                       ("path","lang","https_proxy","http_proxy","no_proxy","all_proxy","ssl_cert_file","node_extra_ca_certs",
                        "systemroot","windir","comspec","pathext","temp","tmp")}
                env["HOME"] = temp
                if WINDOWS:
                    env.update(USERPROFILE=temp, LOCALAPPDATA=temp, APPDATA=temp, PYTHONUTF8="1")
                deadline = time.monotonic() + 850

                def npm(*args):
                    return subprocess.run([node, cli, *args, "--ignore-scripts", "--no-audit", "--no-fund",
                        "--registry=https://registry.npmjs.org", "--cache", str(home/"npm-cache")],
                        cwd=stage, env=env, timeout=max(1, deadline-time.monotonic()),
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)

                # Seed npm's private content cache. npm ci still checks the
                # unmodified lockfile, including the platform package integrity.
                archive = None
                try:
                    archive = kernel_archive.fetch(home, MANIFEST, PLATFORM, deadline - 310)
                    npm("cache", "add", archive.absolute(), "--offline")
                except (OSError, HTTPException, ValueError):
                    pass  # Proxies without byte ranges still work via npm ci.
                result = npm("ci", "--omit=dev", "--include=optional", "--prefer-offline")
                if result.returncode or not os.access(stage/BINARY,os.X_OK):
                    raise ValueError("incomplete SDK")
                if archive is not None:
                    archive.unlink(missing_ok=True)
                stage.rename(dest)
                attach_windows(MANIFEST.parent, home)
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            raise ModelError(503,"kernel_download_failed","Claude Code 下载未完成，请检查网络后重新选择。") from error
