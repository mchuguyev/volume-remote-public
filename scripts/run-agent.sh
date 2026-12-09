#!/bin/zsh

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
LOG_DIR="$HOME/Library/Logs/VolumeRemote"
AGENT_LOG="$LOG_DIR/agent.log"
PROCESS_NAME="Volume Remote Agent"
APP_BUNDLE="$HOME/Applications/$PROCESS_NAME.app"
APP_CONTENTS_DIR="$APP_BUNDLE/Contents"
APP_MACOS_DIR="$APP_CONTENTS_DIR/MacOS"
APP_RESOURCES_DIR="$APP_CONTENTS_DIR/Resources"
APP_HELPERS_DIR="$APP_CONTENTS_DIR/Helpers"
APP_LAUNCHER="$APP_MACOS_DIR/$PROCESS_NAME"
APP_HELPER="$APP_HELPERS_DIR/$PROCESS_NAME"
APP_PID_FILE="$APP_CONTENTS_DIR/helper.pid"
APP_ICON_SOURCE="/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericSpeaker.icns"
cd "$REPO_ROOT"

ensure_app_bundle_launcher() {
  local python_bin
  local python_real_bin
  local python_prefix
  local lsregister

  if [[ -x "$REPO_ROOT/venv/bin/python" ]]; then
    python_bin="$REPO_ROOT/venv/bin/python"
  else
    python_bin=$(command -v python3 || true)
  fi

  if [[ -z "$python_bin" || ! -x "$python_bin" ]]; then
    echo "Python binary is not executable: ${python_bin:-missing}" >&2
    exit 1
  fi

  python_real_bin="${python_bin:A}"
  python_prefix=$("$python_bin" -c 'import sys; print(sys.prefix)')

  mkdir -p "$APP_MACOS_DIR" "$APP_RESOURCES_DIR" "$APP_HELPERS_DIR" "$LOG_DIR"
  cp -f "$python_real_bin" "$APP_HELPER"
  chmod +x "$APP_HELPER"

  if [[ -f "$python_prefix/pyvenv.cfg" && -d "$python_prefix/lib" ]]; then
    cp -f "$python_prefix/pyvenv.cfg" "$APP_CONTENTS_DIR/pyvenv.cfg"
    if [[ -L "$APP_CONTENTS_DIR/lib" || -e "$APP_CONTENTS_DIR/lib" ]]; then
      rm -rf "$APP_CONTENTS_DIR/lib"
    fi
    ln -sfn "$python_prefix/lib" "$APP_CONTENTS_DIR/lib"
  fi

  if [[ -f "$APP_ICON_SOURCE" ]]; then
    cp -f "$APP_ICON_SOURCE" "$APP_RESOURCES_DIR/AppIcon.icns"
  fi

  cat > "$APP_CONTENTS_DIR/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>CFBundleName</key>
    <string>$PROCESS_NAME</string>
    <key>CFBundleDisplayName</key>
    <string>$PROCESS_NAME</string>
    <key>CFBundleIdentifier</key>
    <string>com.mchuguyev.volume-remote.agent.helper</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundleExecutable</key>
    <string>$PROCESS_NAME</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleIconFile</key>
    <string>AppIcon</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSHighResolutionCapable</key>
    <true/>
  </dict>
</plist>
PLIST

  {
    echo '#!/bin/zsh'
    echo 'set -euo pipefail'
    printf 'export PATH=%q\n' "$PATH"
    printf 'cd %q\n' "$REPO_ROOT"
    printf 'mkdir -p %q\n' "$LOG_DIR"
    printf 'echo "$$" > %q\n' "$APP_PID_FILE"
    printf 'exec -a %q %q %q >> %q 2>&1\n' \
      "$PROCESS_NAME" "$APP_HELPER" "$REPO_ROOT/agent/main.py" "$AGENT_LOG"
  } > "$APP_LAUNCHER"
  chmod +x "$APP_LAUNCHER"

  touch "$APP_BUNDLE"
  lsregister="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
  if [[ -x "$lsregister" ]]; then
    "$lsregister" -f "$APP_BUNDLE" >/dev/null 2>&1 || true
  fi
}

stop_app_bundle_process() {
  local pid

  if [[ -f "$APP_PID_FILE" ]]; then
    pid=$(cat "$APP_PID_FILE" 2>/dev/null || true)
    if [[ -n "$pid" ]]; then
      kill "$pid" >/dev/null 2>&1 || true
    fi
  fi
  /usr/bin/osascript -e 'tell application id "com.mchuguyev.volume-remote.agent.helper" to quit' >/dev/null 2>&1 || true
  pkill -x "$PROCESS_NAME" >/dev/null 2>&1 || true
  pkill -f "$PROCESS_NAME .*${REPO_ROOT}/agent/main.py" >/dev/null 2>&1 || true
}

wait_for_app_bundle_process() {
  local deadline
  local pid

  deadline=$((SECONDS + 20))
  pid=""
  while (( SECONDS < deadline )); do
    if [[ -f "$APP_PID_FILE" ]]; then
      pid=$(cat "$APP_PID_FILE" 2>/dev/null || true)
    fi
    if [[ -n "$pid" ]] && kill -0 "$pid" >/dev/null 2>&1; then
      echo "App helper pid: $pid"
      break
    fi
    sleep 0.25
  done

  if [[ -z "$pid" ]]; then
    echo "App helper did not stay running: $APP_HELPER" >&2
    return 1
  fi

  while kill -0 "$pid" >/dev/null 2>&1; do
    sleep 2
  done
}

ensure_app_bundle_launcher
stop_app_bundle_process
rm -f "$APP_PID_FILE"

echo "Starting Volume Remote agent via Launch Services app bundle"
echo "App bundle: $APP_BUNDLE"
echo "Python helper: $APP_HELPER"

trap stop_app_bundle_process TERM INT

/usr/bin/open -n -g -j "$APP_BUNDLE"
wait_for_app_bundle_process
