#!/bin/zsh

set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO_ROOT=$(cd "$SCRIPT_DIR/.." && pwd)
DEFAULT_CONFIG="$HOME/.config/volume-remote/config.json"
LEGACY_CONFIG="$REPO_ROOT/agent/config.json"
LOG_PATH="$HOME/Library/Logs/VolumeRemote/agent.log"

if [[ -n "${VOLUME_REMOTE_CONFIG:-}" ]]; then
  CONFIG_PATH="${VOLUME_REMOTE_CONFIG/#\~/$HOME}"
  CONFIG_SOURCE="VOLUME_REMOTE_CONFIG"
elif [[ -f "$DEFAULT_CONFIG" ]]; then
  CONFIG_PATH="$DEFAULT_CONFIG"
  CONFIG_SOURCE="default"
else
  CONFIG_PATH="$LEGACY_CONFIG"
  CONFIG_SOURCE="legacy fallback"
fi

if [[ -f "$CONFIG_PATH" ]]; then
  CONFIG_STATE="exists"
else
  CONFIG_STATE="missing"
fi

HTTP_PORT=$(python3 - "$CONFIG_PATH" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1]).expanduser()
try:
    config = json.loads(path.read_text(encoding="utf-8"))
except Exception:
    config = {}
print(int(config.get("http_port", 8880)))
PY
)

if command -v nc >/dev/null 2>&1 && nc -z 127.0.0.1 "$HTTP_PORT" >/dev/null 2>&1; then
  HTTP_STATE="listening"
else
  HTTP_STATE="not listening"
fi

if pgrep -f "cloudflared tunnel --url http://127.0.0.1:${HTTP_PORT}" >/dev/null 2>&1; then
  TUNNEL_PROCESS_STATE="running for port ${HTTP_PORT}"
elif pgrep -x cloudflared >/dev/null 2>&1; then
  TUNNEL_PROCESS_STATE="cloudflared running, port not matched"
else
  TUNNEL_PROCESS_STATE="not running"
fi

TUNNEL_URL=""
if [[ -f "$LOG_PATH" ]]; then
  TUNNEL_URL=$(grep -Eo 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' "$LOG_PATH" 2>/dev/null | tail -n 1 || true)
fi

echo "Volume Remote status"
echo "Config: $CONFIG_PATH ($CONFIG_SOURCE, $CONFIG_STATE)"
echo "HTTP: 127.0.0.1:$HTTP_PORT ($HTTP_STATE)"
echo "cloudflared: $TUNNEL_PROCESS_STATE"
if [[ -n "$TUNNEL_URL" ]]; then
  echo "Tunnel URL: $TUNNEL_URL"
else
  echo "Tunnel URL: not found in $LOG_PATH"
fi
