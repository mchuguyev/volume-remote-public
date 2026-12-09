#!/bin/zsh

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
CONFIG_DIR="$HOME/.config/volume-remote"
CONFIG_PATH="$CONFIG_DIR/config.json"
EXAMPLE_PATH="$REPO_ROOT/agent/config.example.json"

mkdir -p "$CONFIG_DIR"

if [[ ! -f "$CONFIG_PATH" ]]; then
  cp "$EXAMPLE_PATH" "$CONFIG_PATH"
  chmod 600 "$CONFIG_PATH"
  echo "Created config from example: $CONFIG_PATH"
fi

if [[ -n "${EDITOR:-}" ]]; then
  "$EDITOR" "$CONFIG_PATH"
else
  open -a TextEdit "$CONFIG_PATH"
fi
