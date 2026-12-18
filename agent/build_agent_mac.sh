#!/bin/bash
# Builds agent/dist/ActivityMonitorAgent-mac-<arch>.zip (a menu-bar .app, no Python needed on the Mac).
# Must run ON a Mac (Apple Silicon builds "arm", Intel builds "intel").
# GitHub builds both automatically: see .github/workflows/build-mac-agent.yml
set -euo pipefail
cd "$(dirname "$0")"

ARCH=$([ "$(uname -m)" = "arm64" ] && echo arm || echo intel)
PY=${PYTHON:-python3}

[ -d .buildenv-mac ] || "$PY" -m venv .buildenv-mac
source .buildenv-mac/bin/activate
python -m pip install -q -r requirements.txt pyinstaller
python -c "import tkinter; tkinter.Tcl()"   # the registration window needs Tk

rm -rf build dist/ActivityMonitorAgent.app
python -m PyInstaller --noconfirm --clean --windowed \
  --name ActivityMonitorAgent \
  --osx-bundle-identifier com.activitymonitor.agent \
  --hidden-import pystray._darwin \
  --distpath dist --workpath build --specpath build \
  agent.py

APP=dist/ActivityMonitorAgent.app
PLIST="$APP/Contents/Info.plist"
# Menu-bar only (no Dock icon), and the text macOS shows when asking for Screen Recording permission.
/usr/libexec/PlistBuddy -c "Add :LSUIElement bool true" "$PLIST" 2>/dev/null || /usr/libexec/PlistBuddy -c "Set :LSUIElement true" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :NSScreenCaptureUsageDescription string Your company records the active window title and periodic screenshots for work-activity monitoring." "$PLIST" 2>/dev/null || true
codesign --force --deep --sign - "$APP"   # ad-hoc signature (required on Apple Silicon)

# Smoke test: the built app starts and the platform functions work on this Mac.
"$APP/Contents/MacOS/ActivityMonitorAgent" --version
"$APP/Contents/MacOS/ActivityMonitorAgent" --self-test

OUT="dist/ActivityMonitorAgent-mac-$ARCH.zip"
rm -f "$OUT"
ditto -c -k --keepParent "$APP" "$OUT"
rm -rf "$APP"
echo "Built: $(pwd)/$OUT"
