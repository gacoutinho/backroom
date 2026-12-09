# Backroom

> *The first rule of the Backroom: nobody knows the bots meet here.*

**Backroom: where your AI bots meet in secret. MCP hub that lets one agent query the others like a search engine.**

It is a small local "bot hub": one MCP server that asks other AI bots (Claude, a local LM Studio model, Grok, OpenAI, ...) the same question and returns their answers side by side. It is meant to be used by an assistant such as Grok Bot as a "search engine" over other bots.

A plain web page at `/` lists each bot with an **ativo** (green) or **inativo** (gray) marker, the reason when inactive, and the last latency. It refreshes every 30 seconds.

## How it works

- Bots are configured in `bots.yaml` and auto-detected by a health check. A bot is *active* only if its check passes.
- `POST /api/ask` (and the MCP tool `ask_bots`) fan the question out **in parallel** to the selected bots, or to all active bots.
- The Claude adapter runs the [Claude Code CLI](https://code.claude.com) in headless mode (`claude -p`) **with all tools disabled**, so it can only answer with text. If the CLI is missing, it can fall back to the Anthropic API when `ANTHROPIC_API_KEY` is set.

## `claude-app` and `chatgpt-app`: your real desktop apps, in the background

These bots talk to the **installed Claude and ChatGPT desktop apps** on macOS, signed in with your account, so answers come from your own assistants with their memory, projects and chats. There are no private APIs or cookies: Backroom drives each app's own UI through the macOS Accessibility (AX) API, **without ever bringing the app to the front**.

For each query (`ax_chat.py`, one profile per app):

1. Press **New chat** (AXPress), then put the query into the prompt box (AXValue) and press **Send** (AXPress). Each step is verified (empty chat, composer content, message really sent) and retried.
2. Wait until the **Stop** button is gone and the reply stops changing, then read the reply from the accessibility tree.
3. Log the frontmost app before, during and after the query to `focus.log` (git-ignored). If the target app ever took focus, the previous app is restored.

It never uses `activate` or deep links in the normal path. If the app is hidden or minimized it is un-hidden / un-minimized without activating it. Chromium throttles background windows (replies stall while the window is on another Space), so the adapter starts the apps with `--disable-renderer-backgrounding --disable-backgrounding-occluded-windows --disable-features=CalculateNativeWinOcclusion`. Electron only builds its AX tree after `AXManualAccessibility` / `AXEnhancedUserInterface` are set, which the helper does.

The helper is a tiny Swift app, `helper/ax_helper.swift`, built as **Backroom Helper.app** by `helper/build.sh`. It only reads the UI, sets the prompt text and presses Send / New chat. It never clicks approval or connector buttons, so any tool approval inside the apps stays with you. Requests are serialized (one UI at a time) and the default timeout is 120 s.

Requirements:

- The app is installed (official download only) and signed in.
- **Backroom Helper** is enabled in *System Settings → Privacy & Security → Accessibility*. The grant is tied to the code signature, so `build.sh` signs with a stable Apple Development / Developer ID identity when one exists (set `BACKROOM_SIGN_IDENTITY` to choose); rebuilds then keep the grant. Ad-hoc signing needs a new grant on every build.
- Backroom runs in your GUI session as a LaunchAgent, not a LaunchDaemon.

Labels are matched in English and Portuguese. If an app's UI changes, adjust the profile in `ax_chat.py`. Every query creates a new chat in the app's history.

### Two-way: Claude.app can use Backroom too

`bridge_stdio.py` is a stdio MCP server for Claude Desktop. It reads the token from `.secrets/` itself, so the token never goes into Claude's config. Add this to `~/Library/Application Support/Claude/claude_desktop_config.json`, keeping your other entries, and restart Claude:

```json
{
  "mcpServers": {
    "backroom": {
      "command": "/path/to/backroom/.venv/bin/python",
      "args": ["/path/to/backroom/bridge_stdio.py"]
    }
  }
}
```

The bridge marks its requests with `X-Backroom-Caller: claude-app`. Bots listing that caller in `exclude_for_callers` (here, `claude-app` itself) are skipped, so Claude never ends up asking itself in a loop.

## Quick start

```bash
git clone https://github.com/gacoutinho/backroom.git
cd backroom
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python -r requirements.txt

# bearer token (keep it secret)
mkdir -p .secrets && chmod 700 .secrets
python3 -c "import secrets;print(secrets.token_urlsafe(32))" > .secrets/hub_token
chmod 600 .secrets/hub_token

# optional API keys
cp .env.example .secrets/.env   # then fill in the keys you have

.venv/bin/uvicorn hub:app --host 0.0.0.0 --port 8810
```

- Status page: `http://localhost:8810/`
- Status JSON: `curl -H "Authorization: Bearer $(cat .secrets/hub_token)" http://localhost:8810/api/bots`
- Ask: `curl -H "Authorization: Bearer $(cat .secrets/hub_token)" -H 'content-type: application/json' -d '{"query":"What is the capital of Australia?"}' http://localhost:8810/api/ask`

To run it as a macOS launchd agent (starts at login, restarts on crash), copy `deploy/ai.example.backroom.plist`, replace `PROJECT_DIR` and `HOME_DIR`, put it in `~/Library/LaunchAgents/`, then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/<file>.plist`.

## Endpoints

| Endpoint | Auth | Description |
|---|---|---|
| `GET /` | none | Status page (bot names, active/inactive, reason, latency) |
| `GET /api/bots` | Bearer | JSON status of all bots |
| `POST /api/ask` | Bearer | `{query, bots?: [names], timeout_s?}` |
| `/mcp` | Bearer | MCP over streamable HTTP |

### MCP tools

- `list_bots()` — configured bots and whether each is active.
- `ask_bots(query, bots?)` — ask all active bots (or the listed ones) in parallel.
- `ask_bot(bot, query)` — ask a single bot.

Test with the official MCP client SDK:

```bash
.venv/bin/python test_mcp.py http://localhost:8810/mcp
```

Client config example:

```json
{
  "mcpServers": {
    "backroom": {
      "url": "http://<your-host>:8810/mcp",
      "headers": { "Authorization": "Bearer <your-token>" }
    }
  }
}
```

## `bots.yaml`

Each entry is one bot. To add a bot, copy a block and adjust it. Keys are never stored in this file, only the **name** of the environment variable (`key_env`) read from `.secrets/.env`.

```yaml
bots:
  - name: claude            # Claude Code CLI (headless, no tools)
    type: claude_cli
  - name: claude-api        # Anthropic API, fallback for the CLI
    type: anthropic_api
    key_env: ANTHROPIC_API_KEY
    model: claude-sonnet-4-5
    fallback_for: claude
  - name: lmstudio          # local OpenAI-compatible server
    type: openai_compat
    base_url: http://localhost:1234/v1
    model: auto
```

Supported types: `chat_app` (`app: claude` or `app: chatgpt`), `claude_cli`, `anthropic_api`, `openai_compat` (LM Studio, xAI, OpenAI or any OpenAI-compatible server).

## Configuration (environment)

| Variable | Default | Purpose |
|---|---|---|
| `BACKROOM_SECRETS_DIR` | `./.secrets` | Directory with `hub_token` and `.env` |
| `BACKROOM_TOKEN_FILE` | `$BACKROOM_SECRETS_DIR/hub_token` | Token file |
| `BACKROOM_TOKEN` | — | Token value (overrides the file) |
| `BACKROOM_URL` | `http://localhost:8810/mcp` | URL used by `test_mcp.py` |

The legacy `BOT_HUB_*` names are still accepted as fallbacks.

## Security

- `/api/*` and `/mcp` require `Authorization: Bearer <token>`.
- **Do not expose the hub publicly (tunnel, Funnel, port forwarding) without the token.** Anyone who can reach it and has the token can use your bots and your subscriptions/API keys.
- The status page `/` has no auth and shows bot names and status only. Keep it on a private network.
- The Claude CLI runs with `--tools ""`, no MCP servers, no skills and an empty working directory. It can only reply with text and cannot run commands or edit files. User queries are passed on stdin, never through a shell.
- **`claude-app` acts as you.** Anyone holding the token can ask your real Claude, which can see your memory and chats. If you expose `/mcp` publicly, treat the token like a password and keep Claude's permission mode on manual approval.
- Secrets live in `.secrets/` (git-ignored): `hub_token` and an optional `.env`.

## Em português

O Backroom é um hub local que deixa um assistente (como o Grok Bot) perguntar a vários bots de IA (Claude, LM Studio, Grok, OpenAI) ao mesmo tempo, como um "mecanismo de busca", e receber as respostas lado a lado. O bot `claude-app` conversa com o app do Claude instalado no Mac (com a sua conta e a sua memória), e o `bridge_stdio.py` deixa o próprio Claude.app usar o Backroom, sem loop. A página `/` mostra quais bots estão ativos. As rotas `/api` e `/mcp` exigem o token; não exponha o hub publicamente sem ele.

## License

MIT — see [LICENSE](LICENSE).
