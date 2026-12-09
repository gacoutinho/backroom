# Installing Backroom

Two ways: the one-command installer (recommended) or the manual steps below. Either way you end up with:

1. a hub running on `127.0.0.1:8810`,
2. a bearer token in `.secrets/hub_token`,
3. (macOS) the **Backroom Helper** with the Accessibility permission, so Backroom can talk to the Claude, ChatGPT and Grok Bot desktop apps,
4. Backroom registered in each MCP client you use.

Contents: [Requirements](#requirements) · [One command](#one-command) · [What the installer hooks up](#what-the-installer-hooks-up) · [Manual steps per client](#manual-steps-per-client) · [Accessibility](#accessibility-once) · [Funnel](#public-url-tailscale-funnel) · [The Grok Bot bot](#the-grok-bot-bot) · [Uninstall](#uninstall) · [Troubleshooting](#troubleshooting)

## Requirements

- macOS 13 or later for the desktop-app bots (the hub itself also runs on Linux with the CLI and API bots).
- Python 3.10+ (the installer uses [uv](https://docs.astral.sh/uv/) and Python 3.13 when `uv` is present, else the newest `python3.x` it finds).
- Xcode command line tools for the helper (`xcode-select --install`). Without them everything except the desktop-app bots works.
- Optional: the desktop apps you want to use (Claude, ChatGPT, Grok Bot), signed in.

## One command

```bash
git clone https://github.com/gacoutinho/backroom.git
cd backroom
./install.sh
```

It is safe to re-run (for example after installing a new client). What it does, in order:

1. creates `.venv` and installs the pinned `requirements.txt`;
2. generates `.secrets/hub_token` (random, mode 600, never printed) and `.secrets/.env` for optional API keys;
3. builds and signs the Accessibility helper, and tells you whether the permission is already granted;
4. writes a launchd agent (`~/Library/LaunchAgents/<label>.plist`) and starts the hub;
5. hooks Backroom into every supported client it finds, backing each config up first;
6. prints a status line per client plus the manual steps that remain.

Options:

| Option | Meaning |
|---|---|
| `--port 8810` / `--host 127.0.0.1` | where the hub listens (localhost by default) |
| `--label ai.backroom.hub` | launchd label of the service |
| `--no-service` | do not install the launchd agent (run `.venv/bin/uvicorn hub:app` yourself) |
| `--no-helper` | skip the Accessibility helper (CLI/API bots only) |
| `--no-menubar` | do not build/install the Dock app (`~/Applications/Backroom.app`) |
| `--no-clients` | do not touch any client config |
| `--only a,b` / `--skip c` | limit the clients: `claude-desktop`, `chatgpt`, `claude-code`, `cursor`, `windsurf`, `gemini` |
| `--dry-run` | print what would happen, change nothing |

## What the installer hooks up

Every client gets the same stdio bridge, `bridge_stdio.py --caller <client>`. The bridge reads the token itself, so **no config file ever contains the token**, and the `--caller` name lets the hub refuse loops (a client is never routed back to itself).

| Client | Config touched | Caller | After install |
|---|---|---|---|
| Claude Desktop | `~/Library/Application Support/Claude/claude_desktop_config.json` | `claude-app` | quit and reopen Claude |
| ChatGPT app (Codex) | `~/.codex/config.toml` (`[mcp_servers.backroom]`) | `chatgpt-app` | quit and reopen the app |
| Claude Code CLI | `claude mcp add --scope user` (`~/.claude.json`) | `claude-code` | new `claude` sessions |
| Cursor | `~/.cursor/mcp.json` | `cursor` | enable *backroom* in Cursor > Settings > MCP if it is off |
| Windsurf | `~/.codeium/windsurf/mcp_config.json` | `windsurf` | restart Windsurf |
| Gemini CLI | `~/.gemini/settings.json` | `gemini-cli` | new `gemini` sessions |
| Grok Bot | not automatic | `grok` | [manual step](#the-grok-bot-bot) |

Safety: before a file is edited it is copied to `<file>.bak-<timestamp>` next to it, and recorded in `.install-state.json`. Only the `backroom` entry is added; everything else in the file is kept byte for byte (TOML) or key for key (JSON). Run `.venv/bin/python scripts/clients.py status` any time to see what is configured.

Why the ChatGPT app can use it without a prompt on every call: the bridge marks its three tools as read-only (`readOnlyHint`) and describes them as plain text requests, so the app does not ask for a per-call approval. If you want the app to ask anyway, set `default_tools_approval_mode = "prompt"` under `[mcp_servers.backroom]` in `~/.codex/config.toml`.

## Manual steps per client

Use these when you skipped the installer, or for a client it does not know. In every case the command is the venv Python and the bridge (adjust the path to where you cloned the repo):

```text
command: /path/to/backroom/.venv/bin/python
args:    /path/to/backroom/bridge_stdio.py --caller <client-name>
```

- **Claude Desktop**: *Settings > Developer > Edit Config*, add under `mcpServers`:
  `"backroom": {"command": "/path/to/backroom/.venv/bin/python", "args": ["/path/to/backroom/bridge_stdio.py", "--caller", "claude-app"]}`, save, quit and reopen Claude.
- **ChatGPT app**: edit `~/.codex/config.toml` and add
  ```toml
  [mcp_servers.backroom]
  command = "/path/to/backroom/.venv/bin/python"
  args = ["/path/to/backroom/bridge_stdio.py", "--caller", "chatgpt-app"]
  startup_timeout_sec = 30
  tool_timeout_sec = 300
  ```
  then quit and reopen the app. (The app starts MCP servers without your environment variables, which is why the caller is a command-line argument.)
- **Claude Code**: `claude mcp add --scope user backroom -- /path/to/backroom/.venv/bin/python /path/to/backroom/bridge_stdio.py --caller claude-code`
- **Cursor**: *Settings > MCP > Add new MCP server*, or put the same `mcpServers` entry as Claude Desktop (with `--caller cursor`) in `~/.cursor/mcp.json`.
- **Any other MCP client**: use the stdio command above, or the HTTP form `{"url": "http://127.0.0.1:8810/mcp", "headers": {"Authorization": "Bearer <token>"}}` (get the token with `cat .secrets/hub_token`).

## Dock app

The installer builds `Backroom.app` (needs macOS 13+ and the Xcode command line tools), copies it to `~/Applications`, pins it to the Dock (`scripts/dock.py`, Dock plist backed up as `com.apple.dock.plist.bak-<time>`), and installs the launchd agent `ai.backroom.app` (starts at login, relaunches on crash; a normal Quit stays quit). It calls the local hub with the token from `.secrets/hub_token`, so keep the repo outside Desktop/Documents/Downloads (macOS would ask for folder access there).

Use: open it from the Dock. Type the question, choose **Perguntar para** (one, several or all installed bots) and optionally **Enviar resposta para** (the bot whose chat receives the answers, prefixed `[Backroom] Resposta do <bot> para: <question>`), then **Ask** (⌘↩). One card per bot appears immediately and fills in as answers arrive. Command line: `Backroom --set-login on|off`, `Backroom --selftest "question" [bot,bot]`. Uninstall removes the app, its Dock tile and the launchd agent.

Bot-to-bot routing from MCP clients: `relay(question, to=["claude-app"], deliver_to="grok")`.

## Accessibility (once)

macOS only lets an app read and press another app's buttons if you allow it. Backroom does this through a small helper app, so you allow exactly one thing:

1. *System Settings > Privacy & Security > Accessibility*
2. turn on **Backroom Helper** (the installer opens this pane when it is not granted yet).

The helper is signed with a stable identity when your keychain has an *Apple Development* or *Developer ID* certificate, so rebuilding does not ask again. With the ad-hoc fallback you must re-grant after every rebuild. Set `BACKROOM_SIGN_IDENTITY` to pick a certificate. The helper never presses anything except *New chat* and *Send*.

## Public URL (Tailscale Funnel)

Only needed for cloud agents (Grok Bot) that cannot reach your Mac directly.

```bash
tailscale funnel --bg --set-path /mcp 8810      # publishes ONLY /mcp
tailscale funnel status                         # shows the https URL
tailscale funnel --https=443 off                # stop publishing
```

The URL is `https://<machine>.<tailnet>.ts.net/mcp`. The hub still demands the bearer token, but treat the URL plus token as a password: whoever has both can ask your assistants.

## The Grok Bot bot

Two separate things, do not confuse them:

**1. Grok Bot as a client** (so your Grok Bot agents can ask Claude, ChatGPT, ...). Grok Bot talks to remote MCP servers, so: set up the [Funnel](#public-url-tailscale-funnel), then in Grok Bot open *Connect apps* and add a custom MCP server with the URL above and two headers: `Authorization: Bearer <token>` and `X-Backroom-Caller: grok`.

**2. Grok Bot as a bot** (so Claude and ChatGPT can ask Grok Bot). The `grok` bot in `bots.yaml` drives the Grok Bot desktop app like the other apps. Because that app also hosts the agent that is asking, it has extra rules:

- it sends into one chat, the bot tagged *Main Bot* by default (`target: main`). Set `target: <bot name>` to use a dedicated bot instead (cleanest: create a bot called "Backroom" in the app and use that name);
- it refuses to send while that bot is *working*, or while the message box holds a draft or attachment, so it never talks over you or over a running agent;
- it never takes part in "ask everybody" calls (`in_all: false`): ask for it by name (`ask_bot grok ...`);
- it is excluded for callers named `grok` / `grok-bot`, which is why the header above matters;
- if it has to switch the visible chat, it switches back afterwards;
- the question and the answer appear in that chat's history.

The xAI API is a different bot, `grok-api`.

## Uninstall

```bash
./uninstall.sh                # stops the service, removes Backroom from every client, keeps the token and the venv
./uninstall.sh --purge        # also deletes .venv, the helper build, .secrets (token!) and logs
./uninstall.sh --keep-clients # leave the client configs alone
```

Client entries are removed one by one (other settings are untouched; the timestamped backups stay next to each config in case you want to restore one). Remove *Backroom Helper* from *Accessibility* by hand, and run `tailscale funnel --https=443 off` if you published the hub. Delete the repo folder when you are done.

## Troubleshooting

See the table in the [README](../README.md#troubleshooting). Quick checks:

```bash
.venv/bin/python scripts/clients.py status     # which clients are hooked up
.venv/bin/python scripts/smoke_test.py         # asks every active bot one question
tail hub.log                                   # hub errors
launchctl print gui/$(id -u)/ai.backroom.hub | head   # service state (use your --label)
```
