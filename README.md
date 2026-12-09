<div align="center">

# Backroom

*The first rule of the Backroom: nobody knows the bots meet here.*

**One MCP server that lets your agent ask your other AI bots, including the real Claude and ChatGPT desktop apps with your memory, and get the answers side by side.**

[![ci](https://github.com/gacoutinho/backroom/actions/workflows/ci.yml/badge.svg)](https://github.com/gacoutinho/backroom/actions/workflows/ci.yml)
![license](https://img.shields.io/badge/license-MIT-blue)
![platform](https://img.shields.io/badge/macOS-Apple%20Silicon%20%7C%20Intel-lightgrey)

</div>

```text
agent ──MCP──▶ Backroom ──┬─▶ Claude desktop app    (your account, memory and projects, driven in the background)
 (Grok Bot,               ├─▶ ChatGPT desktop app   (same idea)
  Cursor, ...)            ├─▶ Claude Code CLI       (headless, no tools)
                          └─▶ Anthropic / xAI / OpenAI APIs, LM Studio (optional)
```

## Why

Your assistant is good, but your *other* assistants know things it does not: your Claude has months of memory and projects, your ChatGPT has its own. Backroom turns them into a search engine for your agent: one question in, answers from every bot out, in parallel.

- **Real apps, real memory.** `claude-app` and `chatgpt-app` drive the desktop apps you are already signed in to. No private APIs, no cookies, no extra subscription.
- **Silent.** The apps stay in the background. The target app is never brought to the front, and every query logs the frontmost app before, during and after (`focus.log`) to prove it.
- **Safe by default.** Bearer token on every call, the CLI runs with no tools, the helper only presses *New chat* and *Send* (never an approval button), and Claude can never end up asking itself.
- **Small.** About 1,000 lines of Python and Swift: one FastAPI/FastMCP app, one adapter, one small Swift helper.

## How it works

```mermaid
flowchart LR
    A[Agent<br/>Grok Bot, Cursor, ...] -- "MCP /mcp + Bearer token" --> H[Backroom hub<br/>FastAPI + FastMCP]
    H --> CLI[Claude Code CLI<br/>no tools]
    H --> API[APIs / LM Studio<br/>optional]
    H --> AX[ax_chat adapter]
    AX -- "AXPress / AXValue<br/>never activates the app" --> HELP[Backroom Helper.app<br/>Accessibility]
    HELP --> CL[Claude.app]
    HELP --> GP[ChatGPT.app]
    CL -. "bridge_stdio.py<br/>X-Backroom-Caller: claude-app" .-> H
```

For each question to a desktop app (`ax_chat.py`):

1. Press **New chat** (only if the current chat is not already empty), put the query in the prompt box and press **Send**. Every step is verified and retried (empty chat, exact text in the box, message really sent).
2. Poll the accessibility tree every ~0.3 s until the **Stop** button is gone, the reply's action bar is there and the text stopped changing.
3. Return the reply. A focus record goes to `focus.log`; if the app ever took the focus, the previous app gets it back.

Requests to the *same* app are queued (one UI, one conversation at a time); different apps and non-UI bots run in parallel.

## Quickstart (macOS)

```bash
git clone https://github.com/gacoutinho/backroom.git
cd backroom
./install.sh
```

That one command creates the virtualenv, installs the pinned dependencies, generates a random token in `.secrets/hub_token` (never printed), builds and signs the Accessibility helper, installs a launchd service and prints the MCP URL plus config snippets. It is safe to re-run.

Then:

1. **Grant Accessibility once**: *System Settings > Privacy & Security > Accessibility > Backroom Helper* (the installer opens the pane and tells you if it is already granted).
2. Open the **Claude** and/or **ChatGPT** desktop app and sign in. Backroom will relaunch them with background-friendly flags when it needs to.
3. Connect your agent with the snippet the installer printed (`./scripts/show-config.sh --reveal` shows it with the real token), then check everything: `.venv/bin/python scripts/smoke_test.py`.

The installer also **hooks Backroom into every MCP client it finds** (Claude Desktop, the ChatGPT app, Claude Code, Cursor, Windsurf, Gemini CLI), backing up each config first, and prints a status line per client. Grok Bot needs one manual step (it is a cloud agent, so it needs the Funnel URL). Options: `--only a,b`, `--skip c`, `--no-clients`, `--no-menubar`, `--port`, `--host`, `--label`, `--no-service`, `--no-helper`, `--dry-run`. Remove with `./uninstall.sh` (takes Backroom out of every client again; `--purge` also deletes the venv, token and logs).

**Full step-by-step manual, including every manual step: [docs/INSTALL.md](docs/INSTALL.md).**

On Linux or without Xcode tools the hub still runs with the CLI and API bots: `./install.sh --no-helper --no-service`, then `.venv/bin/uvicorn hub:app --port 8810`.

### Every client, no loops

Each client gets `bridge_stdio.py --caller <name>`. The bridge reads the token itself, so it never lands in a client config, and sends `X-Backroom-Caller: <name>`; bots that list that caller in `exclude_for_callers` are skipped, so Claude never ends up asking Claude (or ChatGPT asking ChatGPT, or Grok Bot asking Grok Bot). The three tools are marked read-only, so apps like ChatGPT run them without a per-call approval prompt.

### Reach it from a cloud agent

```bash
tailscale funnel --bg --set-path /mcp 8810      # publishes ONLY /mcp
# stop: tailscale funnel --https=443 off
```

The URL becomes `https://<machine>.<tailnet>.ts.net/mcp`. Keep the token secret: whoever has it can use your accounts.

### Dock app (Mac)

`install.sh` builds **Backroom.app** (SwiftUI, macOS 13+), a normal app that lives in the **Dock** (`~/Applications/Backroom.app`, pinned to the Dock; the Dock plist is backed up first). It opens a large, resizable window (minimum 720x640) with bigger text (⌘+ / ⌘-) and a scrollable list of answers with selectable text. Its logo is an 8-bit pixel-art face with black hair and beard and a square jaw, drawn in code, centered at the bottom of the window and used as the Dock icon.

- **Perguntar para**: one bot, several bots, or all installed bots. Each target gets its own card right away (loading, with elapsed time); the card fills in when that bot answers, and errors and timeouts stay visible in the card.
- **Enviar resposta para**: optionally a destination bot. Each answer is then posted into that bot's chat through the same Accessibility adapter, prefixed with `[Backroom] Resposta do <bot> para: <question>`. An answer is never delivered back to the bot that gave it (anti-loop), and a question that already carries `[Backroom]` is not relayed again.
- Every answer card still has **Copy** and **Forward to…**.
- Always active: a launchd agent (`ai.backroom.app`) starts it at login and relaunches it if it crashes; closing the window keeps it running, and a Dock click brings the window back. A normal Quit stays quit.

The same routing is available to MCP clients as the tool `relay(question, to=[...], deliver_to=...)` (HTTP: `POST /api/relay`). The app only talks to the local hub (`127.0.0.1` + the token in `.secrets/`), so the Accessibility helper does all the app driving. Skip the app with `--no-menubar`; leave it out of the Dock with `BACKROOM_NO_DOCK=1`.

## Supported bots

| Bot | Type | Needs | Notes |
|---|---|---|---|
| `claude-app` | `chat_app` | Claude desktop app signed in, Accessibility | Your real Claude, memory included |
| `chatgpt-app` | `chat_app` | ChatGPT desktop app signed in, Accessibility | Your real ChatGPT, memory included |
| `claude` | `claude_cli` | [Claude Code](https://code.claude.com) logged in | Headless `claude -p`, **all tools disabled** |
| `claude-api` | `anthropic_api` | `ANTHROPIC_API_KEY` | Standby fallback for the CLI |
| `lmstudio` | `openai_compat` | LM Studio server on `:1234` | Local models |
| `grok` | `chat_app` | Grok Bot desktop app signed in, Accessibility | Your Grok Bot agents and memory; asked by name only, never in "ask all" |
| `grok-api` | `openai_compat` | `XAI_API_KEY` | xAI API (not the same thing as `grok`) |
| `openai` | `openai_compat` | `OPENAI_API_KEY` | OpenAI API |

Bots live in `bots.yaml` (copy a block to add one; any OpenAI-compatible server works). A bot is *active* only while its health check passes; the status page at `/` and the `list_bots` tool show who is up and why not. Keys go in `.secrets/.env`, never in the YAML.

### MCP tools

- `list_bots()` – configured bots and whether each is active.
- `ask_bots(query, bots?)` – ask all active bots (or the listed ones) in parallel.
- `ask_bot(bot, query)` – ask one bot.

Each result has `answer`, `error`, `latency_ms` and, for the desktop apps, a `focus` record (`before`, `after`, `seen_during`, `target_ever_frontmost`).

REST works too: `POST /api/ask {"query": "...", "bots": [...]}` and `GET /api/bots`, both with the Bearer token.

## Speed

Measured on a Mac mini (Apple Silicon), same question, median of 3 runs, through MCP:

| Call | Before | After |
|---|---|---|
| `claude-app` | 9.7 s | 4.5 s |
| `chatgpt-app` | 16.7 s | 13.5 s |
| `claude` (CLI) | 2.2 s | 2.3 s |
| `ask_bots` (all active) | 26.3 s | 13.4 s |
| `list_bots` | 0.08 s | 0.01 to 0.07 s |

What changed: adaptive 0.15 s polling instead of fixed sleeps, a single accessibility dump per poll, the app's own "finished" signals (Stop button gone and reply action bar present), no `New chat` press when the chat is already empty, a cheap `lsappinfo` focus probe, a 10 s health-check cache, config files re-read only when they change, and a lock per app instead of one global lock. What is left is mostly the model itself: `chatgpt-app` spends about 10 s of its time thinking with the default model you chose in the app, and the CLI is mostly process start. Re-measure on your machine with `python scripts/bench.py`.

## Security

- `/api/*` and `/mcp` require `Authorization: Bearer <token>`; the status page `/` shows only bot names and status.
- The installer binds to `127.0.0.1` by default. Publishing `/mcp` (Funnel, tunnel, port forward) is your call; the token is then the only protection.
- **The desktop-app bots act as you.** Anyone holding the token can ask your real Claude and ChatGPT, with their memory and chats. Treat the token like a password and keep the apps' tool permissions on manual approval.
- The helper never presses anything except the *New chat* and *Send* labels listed in `ax_chat.py`. It never approves tool calls, connectors or computer-use prompts; if one is pending, the query times out instead.
- The Claude CLI runs with `--tools ""`, no MCP servers, no skills, an empty working directory and no saved session; queries go through stdin, never a shell.
- No private web APIs and no scraped cookies anywhere.
- Secrets live in `.secrets/` (git-ignored, `chmod 700/600`).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Bot shows *sem permissão de Acessibilidade* | Turn on *Backroom Helper* in *System Settings > Privacy & Security > Accessibility*. If it is already on after a rebuild, toggle it off and on. |
| It asks for permission again after every rebuild | The helper was signed ad-hoc. Create a free *Apple Development* certificate (Xcode > Settings > Accounts) or set `BACKROOM_SIGN_IDENTITY`; the grant then survives rebuilds. |
| App bot says *não está aberto* | Open the app once and sign in. |
| Replies hang on "Thinking" / stop button forever | Chromium throttles background windows. Quit the app and let Backroom relaunch it (it adds `--disable-renderer-backgrounding --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion`), or start it with those flags yourself. |
| *a conversa nova não abriu* / *janela do app não está acessível* | Open the app's window once on a screen or Space; macOS hides windows of fullscreen Spaces from Accessibility until then. |
| Query times out and the app shows a prompt | An approval is pending. Backroom never clicks approvals: answer it yourself. |
| Hub does not start | `tail hub.log`; check that the port is free (`lsof -i :8810`). |
| Labels not found after an app update | Adjust the profile in `ax_chat.py` (`PROFILES`): button labels, reply prefixes. |

## Limitations

- macOS only for the desktop-app bots. The apps' UI is the API, so a big app redesign can need a profile tweak.
- Each question opens a **new chat** in the app's history.
- Numbered-list markers are not part of the accessibility text, so a reply's "1." prefixes can be missing.
- One question at a time per app; a long answer (for example a search through past chats) blocks the next one for that app.
- Only text answers; attachments and images are ignored.
- `grok` (the Grok Bot app) hosts the agent that asks, so it refuses to send while the target bot is working or the message box has a draft, and the exchange shows up in that chat. Details in [docs/INSTALL.md](docs/INSTALL.md#the-grok-bot-bot).

## Layout

```text
hub.py             FastAPI + MCP server, bot registry and health checks
ax_chat.py         Claude / ChatGPT / Grok Bot desktop adapter (background Accessibility driver)
bridge_stdio.py    stdio MCP bridge used by every client (--caller NAME)
bots.yaml          bot definitions
helper/            Swift Accessibility helper + build/sign script
menubar/           Backroom.app, the SwiftUI Dock app (ask / route answers / pixel-art logo) + build script
deploy/            launchd plist template
scripts/           clients.py (hook/unhook every client), smoke_test.py, bench.py, show-config.sh
docs/              INSTALL.md (step-by-step manual)
tests/             pytest unit tests
install.sh  uninstall.sh
```

## Configuration (environment)

| Variable | Default | Purpose |
|---|---|---|
| `BACKROOM_SECRETS_DIR` | `./.secrets` | Directory with `hub_token` and `.env` |
| `BACKROOM_TOKEN_FILE` | `$BACKROOM_SECRETS_DIR/hub_token` | Token file |
| `BACKROOM_TOKEN` | – | Token value (overrides the file) |
| `BACKROOM_URL` | `http://127.0.0.1:8810/mcp` | URL used by `scripts/smoke_test.py` |
| `BACKROOM_SIGN_IDENTITY` | first Apple Development / Developer ID | Code-signing identity for the helper |

## Em português

O Backroom é um hub MCP que deixa um assistente (como o Grok Bot) perguntar a vários bots de IA ao mesmo tempo, como um "mecanismo de busca", e receber as respostas lado a lado. Os bots `claude-app` e `chatgpt-app` conversam com os apps instalados no seu Mac, já logados na sua conta e com a sua memória, em segundo plano e sem roubar o foco. Instalação: `git clone https://github.com/gacoutinho/backroom.git && cd backroom && ./install.sh`, depois ative *Backroom Helper* em Ajustes > Privacidade e Segurança > Acessibilidade. As rotas `/api` e `/mcp` exigem o token; não exponha o hub publicamente sem ele.

## License

MIT
