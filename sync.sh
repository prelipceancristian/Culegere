#!/usr/bin/env bash
set -euo pipefail

# Pull the latest code, sync dependencies, then restart the Culegere web app
# and the MCP server (Streamable HTTP, key-gated) in the background.
# Run from the project root: ./sync.sh

cd "$(dirname "$0")"

WEB_HOST="127.0.0.1"
WEB_PORT="8000"
MCP_HOST="0.0.0.0"   # workaround for the SDK Host-header check behind Cloudflare
MCP_PORT="8100"
BASE_URL="${CULEGERE_MCP_BASE_URL:-https://culegere.cristian-prelipcean.com}"

LOG_DIR="out/logs"
RUN_DIR="out/run"
mkdir -p "$LOG_DIR" "$RUN_DIR"

stop_existing() {
  for pidfile in "$RUN_DIR/webapp.pid" "$RUN_DIR/mcp.pid"; do
    if [ -f "$pidfile" ]; then
      pid="$(cat "$pidfile")"
      kill "$pid" 2>/dev/null || true
      rm -f "$pidfile"
    fi
  done
  # Also catch instances started manually / from startup terminals.
  pkill -f "culegere\.webapp" 2>/dev/null || true
  pkill -f "culegere\.mcp" 2>/dev/null || true
  sleep 1
}

echo "==> Pulling latest changes..."
git checkout main
git pull --ff-only

echo "==> Syncing dependencies..."
uv sync

if [ ! -f secrets/session_secret.txt ] && [ -z "${CULEGERE_SESSION_SECRET:-}" ]; then
  echo "==> Creating persistent session secret..."
  uv run -q python -c 'import secrets; print(secrets.token_urlsafe(32))' > secrets/session_secret.txt
fi

if [ ! -f secrets/mcp_api_key.txt ] && [ -z "${CULEGERE_MCP_API_KEY:-}" ]; then
  echo "Missing MCP API key. Generate one with: uv run python -m culegere.mcp --generate-key" >&2
  echo "and save it to secrets/mcp_api_key.txt" >&2
  exit 1
fi

stop_existing

echo "==> Starting web app on $WEB_HOST:$WEB_PORT ..."
nohup uv run python -m culegere.webapp --bank bank --host "$WEB_HOST" --port "$WEB_PORT" \
  > "$LOG_DIR/webapp.log" 2>&1 < /dev/null &
echo $! > "$RUN_DIR/webapp.pid"

echo "==> Starting MCP server (streamable-http) on $MCP_HOST:$MCP_PORT ..."
CULEGERE_MCP_BASE_URL="$BASE_URL" \
  nohup uv run python -m culegere.mcp --bank bank --transport streamable-http \
    --host "$MCP_HOST" --port "$MCP_PORT" \
    > "$LOG_DIR/mcp.log" 2>&1 < /dev/null &
echo $! > "$RUN_DIR/mcp.pid"

sleep 2

echo "==> Running. Logs:"
echo "    tail -f $LOG_DIR/webapp.log"
echo "    tail -f $LOG_DIR/mcp.log"
