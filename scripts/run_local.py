#!/usr/bin/env python3
"""Start only Natsum's loopback server. No model, package or external CLI installation."""
import argparse
import json
import os
import subprocess
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
APP = ROOT / "frontend/gloom-app"
WEB = APP / "packages/web"
DIST = APP / "natsum-web-dist"


def build():
    subprocess.run(['node','backend/natsum-core/build-services.mjs'],cwd=ROOT,check=True)
    subprocess.run(['node','backend/natsum-core/build-usage.mjs'],cwd=ROOT,check=True)
    subprocess.run(['node','backend/natsum-pocket/build.mjs','--bundle-only'],cwd=ROOT,check=True)
    subprocess.run(['node','frontend/dumps-host/embed-build.mjs'],cwd=ROOT,check=True)
    if (ROOT / "backend/natsum-pi/build.mjs").is_file():
        subprocess.run(["node", "backend/natsum-pi/build.mjs"], cwd=ROOT, check=True)
    for module in ("workflow/build", "zcode/build", "zcode/build-adapter"):
        subprocess.run(["node", "backend/natsum-" + module + ".mjs"], cwd=ROOT, check=True)
    subprocess.run([str(APP / "node_modules/.bin/vite"), "build", "--config", "vite.natsum.config.ts",
                    "--outDir", str(DIST), "--emptyOutDir", "--logLevel", "warn"], cwd=WEB,
                   env={**os.environ, "NATSUM_FILES_EMBEDDED": "1"}, check=True)

    # The packed modules mount inside Gloom. Never ship a standalone Dumps page.
    shutil.copytree(ROOT / "frontend/dumps-host/public", DIST / "assets/dumps", dirs_exist_ok=True)
    (DIST / "assets/dumps/index.html").unlink(missing_ok=True)

    # The product uses the original Main/preload/Host. Keep its renderer beside
    # the web/Pocket entry instead of deleting it on every source rebuild.
    subprocess.run(['node','backend/natsum-electron/build-bootstrap.mjs'],cwd=ROOT,check=True)
    subprocess.run(['node','backend/natsum-electron/build-renderer.mjs'],cwd=ROOT,check=True)
    shutil.copytree(ROOT/'backend/natsum-electron/dist/renderer',DIST/'assets/electron',dirs_exist_ok=True)


def main():
    parser = argparse.ArgumentParser(description="运行 Natsum 本机工作台")
    parser.add_argument("--workspace", type=Path, required=True, help="允许浏览的本机目录")
    parser.add_argument("--port", type=int, default=5197)
    parser.add_argument("--mcp-config", type=Path, help="独立 MCP 定义文件，仍需逐项启用")
    parser.add_argument("--omlx-port", type=int, default=8000)
    parser.add_argument("--deeksuck-port", type=int, default=8800)
    parser.add_argument("--deeksuck-url", default=os.environ.get('NATSUM_DEEKSUCK_URL','https://ai.iphone5.cn'), help="DeekSuck 账号和模型服务地址")
    parser.add_argument("--no-account", action="store_true")
    parser.add_argument("--no-history", action="store_true")
    parser.add_argument("--state-dir", type=Path, default=Path.home() / ".natsum")
    parser.add_argument("--build", action="store_true")
    args = parser.parse_args()
    path = args.workspace.expanduser().resolve(strict=True)
    if not path.is_dir() or not 1 <= args.port <= 65535:
        parser.error("需要有效的工作区目录和端口")
    db = args.state_dir.expanduser().resolve() / "natsum.sqlite"
    if not args.no_history and db.is_relative_to(path):
        parser.error("请选择工作区之外的 --state-dir，避免通过文件预览访问历史数据库")
    db.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.environ['NATSUM_DATA_ROOT']=str(db.parent)
    if args.build or not (DIST / "natsum.html").exists():
        build()
    if not os.environ.get('NATSUM_SERVICES_CONFIG'):
        state=args.state_dir.expanduser().resolve()
        state.mkdir(parents=True,exist_ok=True,mode=0o700)
        config=state/'services.json'
        try:
            descriptor=os.open(config,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        except FileExistsError:pass
        else:
            with os.fdopen(descriptor,'w') as stream:
                from pi_config import safe_client_config
                defaults=safe_client_config()['defaults']
                json.dump({'deeksuckBaseUrl':args.deeksuck_url if '--deeksuck-url' in sys.argv or os.environ.get('NATSUM_DEEKSUCK_URL') else defaults.get('deeksuckBaseUrl',args.deeksuck_url),
                           'omlxBaseUrl':f'http://127.0.0.1:{args.omlx_port}' if '--omlx-port' in sys.argv else defaults.get('omlxBaseUrl',f'http://127.0.0.1:{args.omlx_port}')},stream)
                stream.write('\n')
        os.environ['NATSUM_SERVICES_CONFIG']=str(config)
    command = [sys.executable, str(ROOT / "backend/natsum-service/service.py"), "--workspace", str(path),
               "--port", str(args.port), "--origin", f"http://127.0.0.1:{args.port}", "--frontend-dir", str(DIST),
               "--enable-omlx", "--omlx-port", str(args.omlx_port)]
    if args.mcp_config:
        command.extend(["--mcp-config", str(args.mcp_config.expanduser().resolve(strict=True))])
    if not args.no_account:
        os.environ['NATSUM_DEEKSUCK_URL']=args.deeksuck_url
        command.extend(["--enable-deeksuck", "--deeksuck-port", str(args.deeksuck_port)])
    if not args.no_history:
        command.extend(["--history-db", str(db)])
    os.execv(sys.executable, command)


if __name__ == "__main__":
    main()
