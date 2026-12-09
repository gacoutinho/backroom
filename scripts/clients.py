#!/usr/bin/env python3
"""Hook Backroom into every MCP client found on this machine (and take it out again).

    python scripts/clients.py status
    python scripts/clients.py install   [--only a,b] [--skip c] [--url http://127.0.0.1:8810] [--dry-run]
    python scripts/clients.py uninstall [--only a,b] [--skip c] [--dry-run]

Each client gets the stdio bridge (`bridge_stdio.py --caller <client>`), so the token never lands in a client
config and the hub can refuse loops (a client is never routed back to itself). Every file is backed up before
it is edited and recorded in `.install-state.json`; uninstall removes only our entry. Clients that need a UI
step or a public URL (Grok Bot) are reported as "manual" with the exact steps.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = Path(os.environ.get("BACKROOM_STATE_FILE") or ROOT / ".install-state.json")
NAME = "backroom"
PY = ROOT / ".venv" / "bin" / "python"
BRIDGE = ROOT / "bridge_stdio.py"
APPS = Path("/Applications")


def home() -> Path:
    return Path(os.environ.get("HOME") or Path.home())


def bridge_args(caller: str, url: str | None) -> list[str]:
    args = [str(BRIDGE), "--caller", caller]
    if url and url.rstrip("/") != "http://127.0.0.1:8810":
        args += ["--url", url.rstrip("/")]
    return args


def backup(path: Path) -> str | None:
    if not path.exists():
        return None
    dst = path.with_name(path.name + time.strftime(".bak-%Y%m%d-%H%M%S"))
    shutil.copy2(path, dst)
    return str(dst)


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(st: dict) -> None:
    STATE.write_text(json.dumps(st, indent=2) + "\n")


# ------------------------------------------------------------------ JSON clients (mcpServers)
def json_entry(caller: str, url: str | None) -> dict:
    return {"command": str(PY), "args": bridge_args(caller, url)}


def json_install(path: Path, caller: str, url: str | None, key: str = "mcpServers") -> dict:
    data = json.loads(path.read_text() or "{}") if path.exists() else {}
    entry = json_entry(caller, url)
    if data.get(key, {}).get(NAME) == entry:
        return {"status": "already", "config": str(path)}
    bak = backup(path)
    data.setdefault(key, {})[NAME] = entry
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return {"status": "configured", "config": str(path), "backup": bak, "created": bak is None}


def json_uninstall(path: Path, key: str = "mcpServers") -> str:
    if not path.exists():
        return "nothing to remove"
    data = json.loads(path.read_text() or "{}")
    if data.get(key, {}).pop(NAME, None) is None:
        return "no backroom entry"
    backup(path)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return "removed"


# ------------------------------------------------------------------ Codex / ChatGPT app (TOML)
def codex_block(caller: str, url: str | None) -> str:
    args = ", ".join(json.dumps(a) for a in bridge_args(caller, url))
    return (f"[mcp_servers.{NAME}]\ncommand = {json.dumps(str(PY))}\nargs = [{args}]\n"
            "startup_timeout_sec = 30\ntool_timeout_sec = 300\n")


def toml_strip(text: str) -> str:
    """Remove [mcp_servers.backroom] and its sub-tables, keep everything else byte for byte."""
    out, skipping = [], False
    for line in text.splitlines(keepends=True):
        m = re.match(r"^\s*\[+([^\]]+)\]+", line)
        if m:
            skipping = m.group(1).strip().strip('"') == f"mcp_servers.{NAME}" or m.group(1).strip().startswith(f"mcp_servers.{NAME}.")
        if not skipping:
            out.append(line)
    return "".join(out).rstrip("\n") + "\n" if out else ""


def codex_install(path: Path, caller: str, url: str | None) -> dict:
    text = path.read_text() if path.exists() else ""
    block = codex_block(caller, url)
    if block in text:
        return {"status": "already", "config": str(path)}
    bak = backup(path)
    new = toml_strip(text)
    new = (new + "\n" if new.strip() else "") + block
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    return {"status": "configured", "config": str(path), "backup": bak, "created": bak is None,
            "note": "Quit and reopen the ChatGPT app to load it (Backroom reopens it with background-safe flags when it needs to)."}


def codex_uninstall(path: Path) -> str:
    if not path.exists() or f"[mcp_servers.{NAME}" not in path.read_text():
        return "no backroom entry"
    backup(path)
    path.write_text(toml_strip(path.read_text()))
    return "removed"


# ------------------------------------------------------------------ Claude Code CLI
def find_claude() -> str | None:
    for c in (shutil.which("claude"), str(home() / ".claude/local/claude"), str(home() / ".local/bin/claude"),
              "/opt/homebrew/bin/claude", "/usr/local/bin/claude"):
        if c and os.access(c, os.X_OK):
            return c
    return None


def claude_code_install(caller: str, url: str | None) -> dict:
    exe = find_claude()
    cfg = home() / ".claude.json"
    cur = subprocess.run([exe, "mcp", "get", NAME], capture_output=True, text=True, timeout=30)
    want = " ".join(bridge_args(caller, url))
    if cur.returncode == 0 and want in cur.stdout.replace("\n", " "):
        return {"status": "already", "config": str(cfg)}
    bak = backup(cfg)
    if cur.returncode == 0:
        subprocess.run([exe, "mcp", "remove", NAME, "--scope", "user"], capture_output=True, text=True, timeout=30)
    r = subprocess.run([exe, "mcp", "add", "--scope", "user", NAME, "--", str(PY), *bridge_args(caller, url)],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        return {"status": "failed", "detail": (r.stderr or r.stdout).strip()[:200]}
    return {"status": "configured", "config": str(cfg), "backup": bak, "created": bak is None}


def claude_code_uninstall() -> str:
    exe = find_claude()
    if not exe:
        return "claude not found"
    r = subprocess.run([exe, "mcp", "remove", NAME, "--scope", "user"], capture_output=True, text=True, timeout=30)
    return "removed" if r.returncode == 0 else "no backroom entry"


# ------------------------------------------------------------------ client table
def _exists(*paths) -> bool:
    return any(Path(p).exists() for p in paths)


CLIENTS = {
    "claude-desktop": dict(
        label="Claude Desktop", caller="claude-app", kind="json",
        path=lambda: home() / "Library/Application Support/Claude/claude_desktop_config.json",
        detect=lambda: _exists(APPS / "Claude.app", home() / "Library/Application Support/Claude"),
        note="Quit and reopen Claude Desktop."),
    "chatgpt": dict(
        label="ChatGPT app (Codex)", caller="chatgpt-app", kind="codex",
        path=lambda: home() / ".codex/config.toml",
        detect=lambda: _exists(APPS / "ChatGPT.app", home() / ".codex")),
    "claude-code": dict(
        label="Claude Code CLI", caller="claude-code", kind="claude-code",
        detect=lambda: find_claude() is not None),
    "cursor": dict(
        label="Cursor", caller="cursor", kind="json",
        path=lambda: home() / ".cursor/mcp.json",
        detect=lambda: _exists(APPS / "Cursor.app", home() / ".cursor"),
        note="Cursor > Settings > MCP: enable 'backroom' if it is off."),
    "windsurf": dict(
        label="Windsurf", caller="windsurf", kind="json",
        path=lambda: home() / ".codeium/windsurf/mcp_config.json",
        detect=lambda: _exists(APPS / "Windsurf.app", home() / ".codeium/windsurf")),
    "gemini": dict(
        label="Gemini CLI", caller="gemini-cli", kind="json",
        path=lambda: home() / ".gemini/settings.json",
        detect=lambda: _exists(home() / ".gemini") or shutil.which("gemini") is not None),
}

MANUAL = {
    "grok": dict(
        label="Grok Bot (desktop app)", detect=lambda: _exists(APPS / "Grok Bot.app"),
        steps=["Grok Bot talks to remote MCP servers, so Backroom needs a public HTTPS URL first:",
               "    tailscale funnel --bg --set-path /mcp <port>      # publishes ONLY /mcp",
               "In Grok Bot: Connect apps > add a custom MCP server",
               "    URL:     https://<your-machine>.<tailnet>.ts.net/mcp",
               "    Header:  Authorization: Bearer <token>        (./scripts/show-config.sh --reveal)",
               "    Header:  X-Backroom-Caller: grok              (so Backroom never sends Grok Bot's own question back to it)"]),
}


def pick(only: str | None, skip: str | None) -> list[str]:
    names = list(CLIENTS)
    if only:
        names = [n for n in only.split(",") if n]
    bad = [n for n in names if n not in CLIENTS]
    if bad:
        sys.exit(f"unknown client(s): {', '.join(bad)} (known: {', '.join(CLIENTS)})")
    return [n for n in names if n not in (skip or "").split(",")]


def install(args) -> int:
    st = load_state()
    rows = []
    for n in pick(args.only, args.skip):
        c = CLIENTS[n]
        if not c["detect"]():
            rows.append((n, c["label"], "skipped", "not installed"))
            continue
        if args.dry_run:
            rows.append((n, c["label"], "would configure", str(c["path"]()) if "path" in c else "claude mcp add"))
            continue
        try:
            if c["kind"] == "json":
                r = json_install(c["path"](), c["caller"], args.url)
            elif c["kind"] == "codex":
                r = codex_install(c["path"](), c["caller"], args.url)
            else:
                r = claude_code_install(c["caller"], args.url)
        except Exception as e:  # keep going: one broken config must not stop the others
            r = {"status": "failed", "detail": f"{type(e).__name__}: {e}"[:200]}
        if r["status"] == "configured":
            prev = st.get(n, {})
            st[n] = {"config": r.get("config"), "backup": r.get("backup") or prev.get("backup"),
                     "created": r.get("created", False) and not prev, "caller": c["caller"]}
        note = r.get("note") or c.get("note") or ""
        detail = {"configured": f"{r.get('config', '')} (backup: {Path(r['backup']).name if r.get('backup') else 'none, new file'})",
                  "already": f"{r.get('config', '')} (already set up)"}.get(r["status"], r.get("detail", ""))
        rows.append((n, c["label"], {"already": "configured"}.get(r["status"], r["status"]), (detail + (" " + note if note else "")).strip()))
    if not args.dry_run:
        save_state(st)
    for n, m in MANUAL.items():
        if m["detect"]() and (not args.only or n in args.only.split(",")) and n not in (args.skip or "").split(","):
            rows.append((n, m["label"], "needs manual step", "see below"))
    report(rows)
    for n, m in MANUAL.items():
        if any(r[0] == n for r in rows):
            print(f"\n  {m['label']}: manual step")
            print("\n".join("    " + s for s in m["steps"]))
    return 1 if any(r[2] == "failed" for r in rows) else 0


def uninstall(args) -> int:
    st = load_state()
    rows = []
    for n in pick(args.only, args.skip):
        c = CLIENTS[n]
        if not c["detect"]() and n not in st:
            rows.append((n, c["label"], "skipped", "not installed"))
            continue
        if args.dry_run:
            rows.append((n, c["label"], "would remove", ""))
            continue
        try:
            res = (json_uninstall(c["path"]()) if c["kind"] == "json" else
                   codex_uninstall(c["path"]()) if c["kind"] == "codex" else claude_code_uninstall())
        except Exception as e:
            res = f"failed: {type(e).__name__}: {e}"[:200]
        entry = st.pop(n, None)
        if entry and entry.get("created") and not args.dry_run and "path" in c and c["path"]().exists():
            leftover = c["path"]().read_text().strip()
            if leftover in ('{"mcpServers": {}}', '{\n  "mcpServers": {}\n}', ""):
                c["path"]().unlink()      # the file only existed because we created it
        extra = f" (backup kept: {Path(entry['backup']).name})" if entry and entry.get("backup") else ""
        rows.append((n, c["label"], "removed" if res == "removed" else "skipped" if "failed" not in res else "failed", res + extra))
    if not args.dry_run:
        if st:
            save_state(st)
        elif STATE.exists():
            STATE.unlink()
    report(rows)
    return 1 if any(r[2] == "failed" for r in rows) else 0


def status(_args) -> int:
    rows = []
    for n, c in CLIENTS.items():
        if not c["detect"]():
            rows.append((n, c["label"], "not installed", ""))
            continue
        if c["kind"] == "claude-code":
            ok = subprocess.run([find_claude(), "mcp", "get", NAME], capture_output=True, text=True, timeout=30).returncode == 0
            where = "claude mcp"
        else:
            p = c["path"]()
            ok = p.exists() and NAME in p.read_text()
            where = str(p)
        rows.append((n, c["label"], "configured" if ok else "not configured", where))
    report(rows)
    return 0


def report(rows) -> None:
    print()
    for n, label, state, detail in rows:
        mark = {"configured": "OK  ", "removed": "OK  ", "skipped": "--  ", "not installed": "--  ", "failed": "FAIL",
                "needs manual step": "TODO", "not configured": "    "}.get(state, "    ")
        print(f"  [{mark}] {label:24} {state:18} {detail}".rstrip())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["install", "uninstall", "status"])
    ap.add_argument("--only", help="comma-separated clients: " + ", ".join(CLIENTS))
    ap.add_argument("--skip", help="comma-separated clients to leave alone")
    ap.add_argument("--url", help="local hub URL if not the default http://127.0.0.1:8810")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    return {"install": install, "uninstall": uninstall, "status": status}[a.action](a)


if __name__ == "__main__":
    sys.exit(main())
