#!/bin/zsh

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
TEMPLATE="$REPO_ROOT/launchd/com.mchuguyev.volume-remote.plist"
AGENT_LABEL="com.mchuguyev.volume-remote"
MENUBAR_LABEL="com.mchuguyev.volume-remote.menubar"
TARGET_DIR="$HOME/Library/LaunchAgents"
TARGET_PLIST="$TARGET_DIR/$AGENT_LABEL.plist"
MENUBAR_PLIST="$TARGET_DIR/$MENUBAR_LABEL.plist"
LOG_DIR="$HOME/Library/Logs/VolumeRemote"
MENUBAR_LOG="$LOG_DIR/menubar.log"
MENUBAR_PROCESS_NAME="Volume Remote"
MENUBAR_APP_BUNDLE="$HOME/Applications/$MENUBAR_PROCESS_NAME.app"
MENUBAR_CONTENTS_DIR="$MENUBAR_APP_BUNDLE/Contents"
MENUBAR_MACOS_DIR="$MENUBAR_CONTENTS_DIR/MacOS"
MENUBAR_RESOURCES_DIR="$MENUBAR_CONTENTS_DIR/Resources"
MENUBAR_HELPERS_DIR="$MENUBAR_CONTENTS_DIR/Helpers"
MENUBAR_LAUNCHER="$MENUBAR_MACOS_DIR/$MENUBAR_PROCESS_NAME"
MENUBAR_HELPER="$MENUBAR_HELPERS_DIR/$MENUBAR_PROCESS_NAME"
MENUBAR_ICON_SOURCE="/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/GenericSpeaker.icns"
PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

ensure_menubar_app_bundle() {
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

  mkdir -p "$MENUBAR_MACOS_DIR" "$MENUBAR_RESOURCES_DIR" "$MENUBAR_HELPERS_DIR" "$LOG_DIR"
  cp -f "$python_real_bin" "$MENUBAR_HELPER"
  chmod +x "$MENUBAR_HELPER"

  if [[ -f "$python_prefix/pyvenv.cfg" && -d "$python_prefix/lib" ]]; then
    cp -f "$python_prefix/pyvenv.cfg" "$MENUBAR_CONTENTS_DIR/pyvenv.cfg"
    if [[ -L "$MENUBAR_CONTENTS_DIR/lib" || -e "$MENUBAR_CONTENTS_DIR/lib" ]]; then
      rm -rf "$MENUBAR_CONTENTS_DIR/lib"
    fi
    ln -sfn "$python_prefix/lib" "$MENUBAR_CONTENTS_DIR/lib"
  fi

  if [[ -f "$MENUBAR_ICON_SOURCE" ]]; then
    cp -f "$MENUBAR_ICON_SOURCE" "$MENUBAR_RESOURCES_DIR/AppIcon.icns"
  fi

  cat > "$MENUBAR_CONTENTS_DIR/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>CFBundleName</key>
    <string>$MENUBAR_PROCESS_NAME</string>
    <key>CFBundleDisplayName</key>
    <string>$MENUBAR_PROCESS_NAME</string>
    <key>CFBundleIdentifier</key>
    <string>$MENUBAR_LABEL</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>CFBundleShortVersionString</key>
    <string>1.0</string>
    <key>CFBundleExecutable</key>
    <string>$MENUBAR_PROCESS_NAME</string>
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
    printf 'exec -a %q %q %q >> %q 2>&1\n' \
      "$MENUBAR_PROCESS_NAME" "$MENUBAR_HELPER" "$REPO_ROOT/agent/menubar_status.py" "$MENUBAR_LOG"
  } > "$MENUBAR_LAUNCHER"
  chmod +x "$MENUBAR_LAUNCHER"

  touch "$MENUBAR_APP_BUNDLE"
  lsregister="/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
  if [[ -x "$lsregister" ]]; then
    "$lsregister" -f "$MENUBAR_APP_BUNDLE" >/dev/null 2>&1 || true
  fi
}

stop_menubar_app() {
  launchctl bootout "gui/$(id -u)" "$MENUBAR_PLIST" >/dev/null 2>&1 || true
  /usr/bin/osascript -e 'tell application id "com.mchuguyev.volume-remote.menubar" to quit' >/dev/null 2>&1 || true
  pkill -f "$MENUBAR_PROCESS_NAME .*menubar_status.py" >/dev/null 2>&1 || true
}

install_agent_launchd() {
  sed \
    -e "s|__REPO_ROOT__|$REPO_ROOT|g" \
    -e "s|__LOG_DIR__|$LOG_DIR|g" \
    "$TEMPLATE" > "$TARGET_PLIST"

  launchctl bootout "gui/$(id -u)" "$TARGET_PLIST" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$TARGET_PLIST"
  launchctl kickstart -k "gui/$(id -u)/$AGENT_LABEL"
}

install_menubar_launchd() {
  cat > "$MENUBAR_PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key>
    <string>$MENUBAR_LABEL</string>

    <key>ProgramArguments</key>
    <array>
      <string>/usr/bin/open</string>
      <string>-g</string>
      <string>-j</string>
      <string>$MENUBAR_APP_BUNDLE</string>
    </array>

    <key>RunAtLoad</key>
    <true/>

    <key>StandardOutPath</key>
    <string>$MENUBAR_LOG</string>

    <key>StandardErrorPath</key>
    <string>$MENUBAR_LOG</string>
  </dict>
</plist>
PLIST

  launchctl bootout "gui/$(id -u)" "$MENUBAR_PLIST" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$MENUBAR_PLIST"
  launchctl kickstart -k "gui/$(id -u)/$MENUBAR_LABEL"
  /usr/bin/open -g -j "$MENUBAR_APP_BUNDLE"
}

mkdir -p "$TARGET_DIR" "$LOG_DIR" "$HOME/Applications"

stop_menubar_app
ensure_menubar_app_bundle
install_agent_launchd
install_menubar_launchd

echo "Installed launchd agent: $TARGET_PLIST"
echo "Installed menu-bar app: $MENUBAR_APP_BUNDLE"
echo "Installed menu-bar autostart: $MENUBAR_PLIST"
echo "Logs: $LOG_DIR/agent.log"
echo "Menu logs: $MENUBAR_LOG"
