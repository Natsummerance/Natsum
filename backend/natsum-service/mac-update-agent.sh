#!/bin/sh
# Natsum macOS 自动更新代理：对比 GitHub 最新 release 与已装版本；
# 有新版则下载 dmg、校验 SHA-256、整包替换 /Applications/Natsum.app 并重启应用。
# 由服务启动时幂等安装为 LaunchAgent（com.natsum.update-agent），每日与登录时各跑一次。
set -eu
REPO=Natsummerance/Natsum
DATA="$HOME/Library/Application Support/Natsum"
UPD="$DATA/updates"
APP=/Applications/Natsum.app
mkdir -p "$UPD"
exec >>"$UPD/agent.log" 2>&1

PLIST_VERSION=$(/usr/libexec/PlistBuddy -c "Print :CFBundleShortVersionString" "$APP/Contents/Info.plist" 2>/dev/null || echo 0.0.0)
LATEST=$(curl -fsSL -H "Accept: application/vnd.github+json" "https://api.github.com/repos/$REPO/releases/latest" | python3 -c "import json,sys;print(json.load(sys.stdin)['tag_name'])" 2>/dev/null || echo "")
if [ -z "$LATEST" ]; then
  echo "$(date -u +%FT%TZ) no latest tag reachable; keep $PLIST_VERSION"
  exit 0
fi
LATEST_VER=${LATEST#v}
NEWER=$(python3 - "$PLIST_VERSION" "$LATEST_VER" <<'PY'
import sys
def key(value):
    parts = []
    for chunk in value.split(".")[:3]:
        digits = "".join(ch for ch in chunk if ch.isdigit())
        parts.append(int(digits or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)
print(1 if key(sys.argv[2]) > key(sys.argv[1]) else 0)
PY
)
if [ "$NEWER" != 1 ]; then
  echo "$(date -u +%FT%TZ) installed $PLIST_VERSION is latest ($LATEST)"
  exit 0
fi
echo "$(date -u +%FT%TZ) updating $PLIST_VERSION -> $LATEST"
DMG="$UPD/Natsum-$LATEST_VER-macOS-arm64.dmg"
if [ ! -s "$DMG" ]; then
  curl -fsSL --http1.1 -o "$DMG" "https://github.com/$REPO/releases/download/$LATEST/Natsum-$LATEST-macOS-arm64.dmg"
fi
SUMS=$(curl -fsSL "https://github.com/$REPO/releases/download/$LATEST/SHA256SUMS.txt" | grep "Natsum-$LATEST_VER-macOS-arm64.dmg" | awk '{print $1}' || true)
if [ -n "$SUMS" ]; then
  GOT=$(shasum -a 256 "$DMG" | awk '{print $1}')
  if [ "$GOT" != "$SUMS" ]; then
    echo "$(date -u +%FT%TZ) checksum mismatch; discarding download"
    rm -f "$DMG"
    exit 1
  fi
fi
MOUNT_POINT=$(hdiutil attach -nobrowse "$DMG" | grep -E "Volumes/" | awk '{print $NF}' | head -1)
if [ -z "$MOUNT_POINT" ] || [ ! -d "$MOUNT_POINT/Natsum.app" ]; then
  echo "$(date -u +%FT%TZ) mount failed"
  exit 1
fi
rm -rf "$APP"
ditto "$MOUNT_POINT/Natsum.app" "$APP"
hdiutil detach "$(dirname "$MOUNT_POINT")" -quiet || hdiutil detach -force -quiet || true
pkill -x Natsum || true
# 服务是独立进程组：不杀的话新应用会附着回旧版本目录的服务。
pkill -f "natsum-service/service.py" || true
sleep 2
open -a Natsum
echo "$(date -u +%FT%TZ) installed $LATEST"