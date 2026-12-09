#!/usr/bin/env bash
# Stop and remove the Backroom service. Keeps your token and settings unless --purge.
#   ./uninstall.sh [--purge] [--keep-clients] [--only a,b] [--skip c] [--label ai.backroom.hub]
set -euo pipefail
cd "$(dirname "$0")"
LABEL=ai.backroom.hub
# shellcheck disable=SC1091
[ -f .install.conf ] && . ./.install.conf
PURGE=0; CLIENTS=1; ONLY=""; SKIP=""
while [ $# -gt 0 ]; do
  case "$1" in
    --purge) PURGE=1; shift ;;
    --keep-clients) CLIENTS=0; shift ;;
    --only) ONLY="$2"; shift 2 ;;
    --skip) SKIP="$2"; shift 2 ;;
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

if [ "$(uname -s)" = Darwin ]; then
  if launchctl bootout "gui/$(id -u)/ai.backroom.app" 2>/dev/null; then echo "stopped ai.backroom.app"; fi
  rm -f "$LA_DIR/ai.backroom.app.plist"
  APP="${BACKROOM_APPS_DIR:-$HOME/Applications}/Backroom.app"
  python3 scripts/dock.py remove "$APP" 2>/dev/null || true
  if [ -d "$APP" ]; then
    "$APP/Contents/MacOS/Backroom" --set-login off >/dev/null 2>&1 || true
    osascript -e 'tell application id "dev.backroom.menubar" to quit' >/dev/null 2>&1 || true
    rm -rf "$APP" && echo "removed $APP (and its launch-at-login entry)"
  fi
fi

if [ "$CLIENTS" = 1 ] && [ -x .venv/bin/python ]; then
  echo "removing Backroom from the MCP clients (your other settings are left alone; backups are kept)"
  CL_ARGS=()
  [ -n "$ONLY" ] && CL_ARGS+=(--only "$ONLY")
  [ -n "$SKIP" ] && CL_ARGS+=(--skip "$SKIP")
  HOME="${BACKROOM_CLIENTS_HOME:-$HOME}" .venv/bin/python scripts/clients.py uninstall ${CL_ARGS[@]+"${CL_ARGS[@]}"} || true
fi

if [ "$PURGE" = 1 ]; then
  rm -rf .venv helper/app menubar/app .sandbox .secrets .install.conf .install-state.json focus.log hub.log __pycache__
  echo "purged .venv, helper build, .secrets (token), logs"
  echo "If you granted Accessibility to \"Backroom Helper\", remove it in System Settings > Privacy & Security > Accessibility."
else
  echo "kept .venv and .secrets (use --purge to delete them too)"
fi
