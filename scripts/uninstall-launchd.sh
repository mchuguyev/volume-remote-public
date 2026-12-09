#!/bin/zsh

set -euo pipefail

TARGET_PLIST="$HOME/Library/LaunchAgents/com.mchuguyev.volume-remote.plist"
MENUBAR_PLIST="$HOME/Library/LaunchAgents/com.mchuguyev.volume-remote.menubar.plist"
MENUBAR_APP="$HOME/Applications/Volume Remote.app"

launchctl bootout "gui/$(id -u)" "$TARGET_PLIST" >/dev/null 2>&1 || true
launchctl bootout "gui/$(id -u)" "$MENUBAR_PLIST" >/dev/null 2>&1 || true
/usr/bin/osascript -e 'tell application id "com.mchuguyev.volume-remote.menubar" to quit' >/dev/null 2>&1 || true
rm -f "$TARGET_PLIST"
rm -f "$MENUBAR_PLIST"
rm -rf "$MENUBAR_APP"

echo "Removed launchd agent: $TARGET_PLIST"
echo "Removed menu-bar autostart: $MENUBAR_PLIST"
echo "Removed menu-bar app: $MENUBAR_APP"
