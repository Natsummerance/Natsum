#!/bin/sh
# This launcher is copied only by the installed desktop. Always run the
# updater from the signed app's own core, including after a manual upgrade.
set -eu
umask 077
APP=/Applications/Natsum.app
RES="$APP/Contents/Resources"
[ "$0" = "${HOME:-}/Library/Application Support/Natsum/updates/mac-update-agent.sh" ] || exit 0
[ -x "$RES/python/bin/python3.13" ] && [ ! -L "$APP" ] || exit 0
/usr/bin/codesign --verify --deep --strict "$APP"
exec "$RES/python/bin/python3.13" -I -B - "$RES" <<'PY'
import sys
sys.path.insert(0, sys.argv[1]+"/core.zip/backend/natsum-service")
from update_agent import run
run()
PY
