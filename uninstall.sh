#!/usr/bin/env bash
# Stop and remove the Backroom service. Keeps your token and settings unless --purge.
#   ./uninstall.sh [--purge] [--claude-desktop] [--label ai.backroom.hub]
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"
LABEL=ai.backroom.hub
# shellcheck disable=SC1091
[ -f .install.conf ] && . ./.install.conf
PURGE=0; CLAUDE_DESKTOP=0
while [ $# -gt 0 ]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --claude-desktop) CLAUDE_DESKTOP=1; shift ;;
    --label) LABEL="$2"; shift 2 ;;
    -h|--help) sed -n '2,3p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 64 ;;
  esac
done
LA_DIR="${BACKROOM_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
PLIST="$LA_DIR/$LABEL.plist"

if [ "$(uname -s)" = Darwin ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "stopped $LABEL" || echo "service $LABEL was not loaded"
  rm -f "$PLIST" && echo "removed $PLIST"
fi

if [ "$CLAUDE_DESKTOP" = 1 ]; then
  ROOT="$ROOT" python3 - <<'PY'
import json, os, shutil, time
from pathlib import Path
cfg = Path(os.environ.get("BACKROOM_CLAUDE_CONFIG") or Path.home() / "Library/Application Support/Claude/claude_desktop_config.json")
if cfg.exists():
    data = json.loads(cfg.read_text())
    if data.get("mcpServers", {}).pop("backroom", None) is not None:
        shutil.copy2(cfg, cfg.with_name(cfg.name + time.strftime(".bak-%Y%m%d-%H%M%S")))
        cfg.write_text(json.dumps(data, indent=2) + "\n")
        print(f"removed the backroom entry from {cfg} (restart Claude Desktop)")
PY
fi

if [ "$PURGE" = 1 ]; then
  rm -rf .venv helper/app .sandbox .secrets .install.conf focus.log hub.log __pycache__
  echo "purged .venv, helper build, .secrets (token), logs"
  echo "If you granted Accessibility to \"Backroom Helper\", remove it in System Settings > Privacy & Security > Accessibility."
else
  echo "kept .venv and .secrets (use --purge to delete them too)"
fi
