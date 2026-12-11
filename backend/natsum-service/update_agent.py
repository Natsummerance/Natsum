"""幂等安装 macOS 自动更新 LaunchAgent（com.natsum.update-agent）。

脚本落在数据根 updates/ 下、plist 落在 ~/Library/LaunchAgents；服务每次启动
都重跑一遍 ensure，保证重装或换工作区后更新代理仍在。失败不阻塞服务启动。
"""
import os
import plistlib
import subprocess
from pathlib import Path

LABEL = "com.natsum.update-agent"


def ensure_update_agent(data_root) -> None:
    root = Path(data_root)
    updates = root / "updates"
    updates.mkdir(parents=True, exist_ok=True)
    script = updates / "mac-update-agent.sh"
    source = Path(__file__).resolve().with_name("mac-update-agent.sh")
    if source.is_file():
        text = source.read_text()
        current = script.read_text() if script.is_file() else None
        if current != text:
            script.write_text(text)
        script.chmod(0o755)
    agents = Path.home() / "Library" / "LaunchAgents"
    agents.mkdir(parents=True, exist_ok=True)
    plist = agents / (LABEL + ".plist")
    body = {
        "Label": LABEL,
        "ProgramArguments": ["/bin/sh", str(script)],
        "RunAtLoad": True,
        "StartCalendarInterval": {"Hour": 4, "Minute": 0},
        "StandardOutPath": str(updates / "agent.log"),
        "StandardErrorPath": str(updates / "agent.err"),
    }
    payload = plistlib.dumps(body)
    if not plist.is_file() or plist.read_bytes() != payload:
        plist.write_bytes(payload)
    domain = f"gui/{os.getuid()}"
    # bootstrap 对已加载的服务报错即忽略；kickstart 让当次启动立刻检查一次。
    subprocess.run(["launchctl", "bootstrap", domain, str(plist)], capture_output=True)
    subprocess.run(["launchctl", "kickstart", f"{domain}/{LABEL}"], capture_output=True)