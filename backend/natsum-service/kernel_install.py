"""Install the locked official Claude SDK into Natsum's private kernel cache."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from omlx import ModelError

PLATFORM = "darwin-arm64" if sys.platform == "darwin" else "linux-x64"
MANIFEST = Path(__file__).resolve().parents[1] / "natsum-claude/runtime"
BINARY = Path("node_modules/@anthropic-ai") / ("claude-agent-sdk-" + PLATFORM) / "claude"

def available(kernel):
    return (kernel == "claude" and bool(os.environ.get("NATSUM_KERNEL_HOME"))
            and Path(os.environ.get("NATSUM_NPM_CLI", "")).is_file()
            and (MANIFEST / "package-lock.json").is_file())

def destination(home, manifest):
    digest = hashlib.sha256((manifest/"package-lock.json").read_bytes()).hexdigest()[:16]
    return Path(home) / ("claude-" + PLATFORM + "-" + digest)

def prepare(kernel):
    if not available(kernel):
        raise ModelError(409, "kernel_unavailable", "该内核没有可用的安装源")
    home = Path(os.environ["NATSUM_KERNEL_HOME"])
    dest = destination(home, MANIFEST)
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (home/"claude-install.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (dest/BINARY).is_file(): return
        try:
            with tempfile.TemporaryDirectory(dir=home) as temp:
                stage = Path(temp)/"runtime"
                stage.mkdir()
                for name in ("package.json", "package-lock.json"):
                    shutil.copyfile(MANIFEST/name,stage/name)
                cli = Path(os.environ["NATSUM_NPM_CLI"])
                node = cli.parents[4]/"bin/node"
                env = {k:v for k,v in os.environ.items() if k.lower() in
                       ("path","lang","https_proxy","http_proxy","no_proxy","all_proxy","ssl_cert_file","node_extra_ca_certs")}
                env["HOME"] = temp
                result = subprocess.run([node, cli, "ci", "--omit=dev", "--include=optional",
                    "--ignore-scripts", "--no-audit", "--no-fund", "--registry=https://registry.npmjs.org",
                    "--cache", str(home/"npm-cache")], cwd=stage, env=env, timeout=850,
                    stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
                if result.returncode or not os.access(stage/BINARY,os.X_OK):
                    raise ValueError("incomplete SDK")
                stage.rename(dest)
        except (OSError,ValueError,subprocess.SubprocessError) as error:
            raise ModelError(503,"kernel_download_failed","Claude Code 下载未完成，请检查网络后重新选择。") from error
