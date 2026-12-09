#!/usr/bin/env bash
# Backroom installer: venv + deps, bearer token, Accessibility helper, launchd service.
# Safe to re-run. Nothing outside this folder and ~/Library/LaunchAgents is touched.
#
#   ./install.sh [--port 8810] [--host 127.0.0.1] [--label ai.backroom.hub]
#                [--no-service] [--no-helper] [--no-menubar] [--no-clients] [--only a,b] [--skip c] [--dry-run]
#   Clients it hooks up by default: claude-desktop, chatgpt, claude-code, cursor, windsurf, gemini (those installed).
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"

PORT=8810; HOST=127.0.0.1; LABEL=ai.backroom.hub
SERVICE=1; HELPER=1; MENUBAR=1; CLIENTS=1; ONLY=""; SKIP=""; DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --no-service) SERVICE=0; shift ;;
    --no-helper) HELPER=0; shift ;;
    --no-menubar) MENUBAR=0; shift ;;
    --no-clients) CLIENTS=0; shift ;;
    --only) ONLY="$2"; shift 2 ;;
    --skip) SKIP="$2"; shift 2 ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 64 ;;
  esac
done

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!!\033[0m  %s\n' "$*" >&2; }
run()  { if [ "$DRY" = 1 ]; then printf '   [dry-run] %s\n' "$*"; else "$@"; fi; }
OS="$(uname -s)"
LA_DIR="${BACKROOM_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
PLIST="$LA_DIR/$LABEL.plist"
HELPER_APP="$ROOT/helper/app/Backroom Helper.app"

# The helper runs as its own app (via `open`), so macOS Accessibility applies to it alone. `open -W` now and
# then returns before the helper ran, so retry until its exit-code file shows up.
helper_call() {
  local out; out="$(mktemp -u /tmp/.backroom-helper.XXXXXX)"
  for _ in 1 2 3 4 5; do
    open -g -n -W -a "$HELPER_APP" --args "$@" --out "$out" >/dev/null 2>&1 || true
    if [ -f "$out.rc" ]; then cat "$out"; rm -f "$out" "$out.rc" "$out.err"; return 0; fi
    sleep 0.3
  done
  rm -f "$out" "$out.err"; echo unknown
}

# ---------------------------------------------------------------- 1. Python venv
say "Python environment (.venv)"
if [ -x .venv/bin/python ] && .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  echo "   reusing .venv ($(.venv/bin/python --version))"
else
  if command -v uv >/dev/null 2>&1; then
    run uv venv --python 3.13 --seed .venv
  else
    PY=""
    for c in python3.13 python3.12 python3.11 python3.10 python3; do
      if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY="$c"; break; fi
    done
    [ -n "$PY" ] || { echo "Python 3.10+ not found. Install it (brew install python@3.13) or uv (brew install uv)." >&2; exit 1; }
    run "$PY" -m venv .venv
  fi
fi
if command -v uv >/dev/null 2>&1; then
  run uv pip install --quiet --python .venv/bin/python -r requirements.txt
else
  run .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
fi

# ---------------------------------------------------------------- 2. secrets
say "Bearer token (.secrets/hub_token)"
run mkdir -p .secrets
run chmod 700 .secrets
if [ -s .secrets/hub_token ]; then
  echo "   already exists, keeping it"
elif [ "$DRY" = 1 ]; then
  echo "   [dry-run] would generate a random token"
else
  (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > .secrets/hub_token)
  chmod 600 .secrets/hub_token
  echo "   generated (never printed; read it with: cat .secrets/hub_token)"
fi
if [ ! -e .secrets/.env ]; then
  run cp .env.example .secrets/.env
  run chmod 600 .secrets/.env
fi
if [ "$DRY" != 1 ]; then
  printf 'PORT=%s\nHOST=%s\nLABEL=%s\n' "$PORT" "$HOST" "$LABEL" > .install.conf
fi

# ---------------------------------------------------------------- 3. Accessibility helper (macOS)
if [ "$OS" = Darwin ] && [ "$HELPER" = 1 ]; then
  say "Accessibility helper (drives the Claude and ChatGPT desktop apps)"
  if ! command -v swiftc >/dev/null 2>&1; then
    warn "swiftc not found: run 'xcode-select --install', then re-run ./install.sh. Skipping; the CLI and API bots still work."
  else
    run ./helper/build.sh
    if [ "$DRY" != 1 ]; then
      TRUSTED=$(helper_call check)
      if [ "$TRUSTED" != yes ]; then
        cat <<MSG

   ONE MANUAL STEP (macOS asks you once, nothing can do it for you):
     System Settings > Privacy & Security > Accessibility > turn on "Backroom Helper"
     (the helper only reads the app UI, fills the prompt box and presses Send / New chat)
MSG
        if [ -t 0 ] && [ -t 1 ]; then
          open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility" 2>/dev/null || true
          helper_call trusted >/dev/null
        fi
      else
        echo "   Accessibility already granted"
      fi
    fi
  fi
fi

# ---------------------------------------------------------------- 3b. Dock app (macOS)
if [ "$OS" = Darwin ] && [ "$MENUBAR" = 1 ]; then
  say "Dock app (Backroom.app: normal app in the Dock, large window)"
  if ! command -v swiftc >/dev/null 2>&1; then
    warn "swiftc not found: skipping the Dock app (run 'xcode-select --install' and re-run, or pass --no-menubar)."
  elif [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 13 ]; then
    warn "the Dock app needs macOS 13+; skipping."
  else
    APPS_DIR="${BACKROOM_APPS_DIR:-$HOME/Applications}"
    run ./menubar/build.sh
    if [ "$DRY" != 1 ]; then
      mkdir -p "$APPS_DIR"
      osascript -e 'tell application id "dev.backroom.menubar" to quit' >/dev/null 2>&1 || true
      rm -rf "$APPS_DIR/Backroom.app"
      ditto menubar/app/Backroom.app "$APPS_DIR/Backroom.app"
      # launchd keeps it running: starts it at login and relaunches it if it crashes (a normal Quit stays quit)
      "$APPS_DIR/Backroom.app/Contents/MacOS/Backroom" --set-login off >/dev/null 2>&1 || true   # old login item, replaced by launchd
      APP_PLIST="$LA_DIR/ai.backroom.app.plist"
      sed -e "s#@APP_LABEL@#ai.backroom.app#g" -e "s#@APP_BIN@#$APPS_DIR/Backroom.app/Contents/MacOS/Backroom#g" \
          deploy/backroom-app.plist.template > "$APP_PLIST"
      plutil -lint "$APP_PLIST" >/dev/null
      launchctl bootout "gui/$(id -u)/ai.backroom.app" 2>/dev/null || true
      for _ in $(seq 1 20); do launchctl print "gui/$(id -u)/ai.backroom.app" >/dev/null 2>&1 || break; sleep 0.25; done
      [ "${BACKROOM_NO_LAUNCH:-0}" = 1 ] || launchctl bootstrap "gui/$(id -u)" "$APP_PLIST" 2>/dev/null || true
      [ "${BACKROOM_NO_DOCK:-0}" = 1 ] || python3 scripts/dock.py add "$APPS_DIR/Backroom.app" || true
      echo "   installed $APPS_DIR/Backroom.app (Dock icon, launchd ai.backroom.app: starts at login, restarts on crash)"
    else
      echo "   [dry-run] would install it to ~/Applications/Backroom.app, pin it to the Dock and add the launchd agent ai.backroom.app"
    fi
  fi
fi

# ---------------------------------------------------------------- 4. service
if [ "$OS" = Darwin ] && [ "$SERVICE" = 1 ]; then
  say "launchd service ($LABEL, $HOST:$PORT)"
  run mkdir -p "$LA_DIR"
  if [ "$DRY" = 1 ]; then
    echo "   [dry-run] would write $PLIST and (re)load it"
  else
    sed -e "s#@LABEL@#$LABEL#g" -e "s#@PROJECT_DIR@#$ROOT#g" -e "s#@HOME_DIR@#$HOME#g" \
        -e "s#@HOST@#$HOST#g" -e "s#@PORT@#$PORT#g" deploy/backroom.plist.template > "$PLIST"
    plutil -lint "$PLIST" >/dev/null
    DOMAIN="gui/$(id -u)"
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
      for _ in $(seq 1 20); do launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break; sleep 0.25; done   # bootout is async
    fi
    for try in 1 2 3 4 5; do
      launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && break
      [ "$try" = 5 ] && { launchctl bootstrap "$DOMAIN" "$PLIST"; exit 1; }
      sleep 1
    done
    launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null || true
    code=000
    for _ in $(seq 1 40); do
      code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/bots" || true)
      [ "$code" = 401 ] && break
      sleep 0.5
    done
    if [ "$code" = 401 ]; then echo "   up: http://127.0.0.1:$PORT (401 without the token, as it should be)"
    else warn "service did not answer on port $PORT yet; see $ROOT/hub.log"; fi
  fi
else
  say "Run it by hand"
  echo "   .venv/bin/uvicorn hub:app --host $HOST --port $PORT"
fi

# ---------------------------------------------------------------- 5. hook Backroom into every MCP client found
if [ "$CLIENTS" = 1 ]; then
  say "MCP clients (each config is backed up first; see .install-state.json)"
  CL_ARGS=(--url "http://127.0.0.1:$PORT")
  [ -n "$ONLY" ] && CL_ARGS+=(--only "$ONLY")
  [ -n "$SKIP" ] && CL_ARGS+=(--skip "$SKIP")
  [ "$DRY" = 1 ] && CL_ARGS+=(--dry-run)
  if [ ! -x .venv/bin/python ]; then
    echo "   (dry run: the virtualenv does not exist yet, showing detection with system python)"
    HOME="${BACKROOM_CLIENTS_HOME:-$HOME}" python3 scripts/clients.py install "${CL_ARGS[@]}" || true
  else
    HOME="${BACKROOM_CLIENTS_HOME:-$HOME}" .venv/bin/python scripts/clients.py install "${CL_ARGS[@]}" || warn "some clients failed (see above); the others are done"
  fi
fi

# ---------------------------------------------------------------- 6. what to do next
say "Done. Connect your clients:"
BACKROOM_PORT="$PORT" BACKROOM_HOST="$HOST" ./scripts/show-config.sh
