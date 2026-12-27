#!/bin/sh
# Chrome's crash handler and updater can outlive the temporary test browser
# and inherit its stderr pipe. Keep the CDP pipes, close only this log pipe.
exec "${NATSUM_CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}" "$@" 2>/dev/null
