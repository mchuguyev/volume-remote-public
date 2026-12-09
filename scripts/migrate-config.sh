#!/bin/zsh

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
SOURCE_CONFIG="$REPO_ROOT/agent/config.json"
TARGET_DIR="$HOME/.config/volume-remote"
TARGET_CONFIG="$TARGET_DIR/config.json"

if [[ ! -f "$SOURCE_CONFIG" ]]; then
  echo "Source config not found: $SOURCE_CONFIG"
  echo "Create it first or copy agent/config.example.json into $TARGET_CONFIG manually."
  exit 1
fi

mkdir -p "$TARGET_DIR"

if [[ -f "$TARGET_CONFIG" ]]; then
  echo "Target already exists: $TARGET_CONFIG"
  echo "Not overwriting it."
  exit 1
fi

cp "$SOURCE_CONFIG" "$TARGET_CONFIG"
chmod 600 "$TARGET_CONFIG"

echo "Migrated config to: $TARGET_CONFIG"
echo "You can now remove the old repo-local config if you want: $SOURCE_CONFIG"
