#!/usr/bin/env bash
# Print the MCP URL and client config snippets. The token is masked unless you pass --reveal.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
PORT=8810; HOST=127.0.0.1
# shellcheck disable=SC1091
[ -f .install.conf ] && . ./.install.conf
PORT="${BACKROOM_PORT:-$PORT}"; HOST="${BACKROOM_HOST:-$HOST}"
TOKEN="<paste the contents of $ROOT/.secrets/hub_token>"
if [ "${1:-}" = "--reveal" ]; then TOKEN="$(cat .secrets/hub_token)"; fi
URL="http://127.0.0.1:$PORT/mcp"
cat <<MSG

  MCP URL (this machine):  $URL
  Auth header:             Authorization: Bearer $TOKEN
  (show the real token:    ./scripts/show-config.sh --reveal)

  Any MCP client (Grok Bot, Cursor, ...):
    { "mcpServers": { "backroom": { "url": "$URL", "headers": { "Authorization": "Bearer $TOKEN" } } } }

  Claude Desktop (so Claude can ask the other bots, no loops):  ./install.sh --claude-desktop
    { "mcpServers": { "backroom": { "command": "$ROOT/.venv/bin/python", "args": ["$ROOT/bridge_stdio.py"] } } }

  Reach it from the internet (for a cloud agent) with Tailscale Funnel, /mcp only:
    tailscale funnel --bg --set-path /mcp $PORT
    -> https://<your-machine>.<tailnet>.ts.net/mcp   (stop with: tailscale funnel --https=443 off)

  Check it:  .venv/bin/python scripts/smoke_test.py $URL

MSG
[ "$HOST" = 127.0.0.1 ] || echo "  note: listening on $HOST (not only localhost); the token is the only protection."
exit 0
