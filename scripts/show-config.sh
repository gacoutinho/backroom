#!/usr/bin/env bash
# Print the MCP URL and the manual client steps. The token is masked unless you pass --reveal.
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

  Clients on this Mac are hooked up by ./install.sh (re-run it after installing a new one;
  status: .venv/bin/python scripts/clients.py status). For anything else, any MCP client takes:
    { "mcpServers": { "backroom": { "url": "$URL", "headers": { "Authorization": "Bearer $TOKEN" } } } }
  or the stdio bridge (no token in the config):
    { "mcpServers": { "backroom": { "command": "$ROOT/.venv/bin/python", "args": ["$ROOT/bridge_stdio.py", "--caller", "<client-name>"] } } }

  Grok Bot (cloud agent: needs a public URL, one manual step in its UI):
    1) tailscale funnel --bg --set-path /mcp $PORT        (publishes ONLY /mcp; stop: tailscale funnel --https=443 off)
    2) Grok Bot > Connect apps > custom MCP server:  https://<your-machine>.<tailnet>.ts.net/mcp
       headers:  Authorization: Bearer <token>    and    X-Backroom-Caller: grok

  Check it:  .venv/bin/python scripts/smoke_test.py $URL
  Full manual: docs/INSTALL.md

MSG
[ "$HOST" = 127.0.0.1 ] || echo "  note: listening on $HOST (not only localhost); the token is the only protection."
exit 0
