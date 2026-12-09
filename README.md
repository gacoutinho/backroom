# Backroom

> *The first rule of the Backroom: nobody knows the bots meet here.*

**Backroom: where your AI bots meet in secret. MCP hub that lets one agent query the others like a search engine.**

It is a small local "bot hub": one MCP server that asks other AI bots (Claude, a local LM Studio model, Grok, OpenAI, ...) the same question and returns their answers side by side. It is meant to be used by an assistant such as Grok Bot as a "search engine" over other bots.

A plain web page at `/` lists each bot with an **ativo** (green) or **inativo** (gray) marker, the reason when inactive, and the last latency. It refreshes every 30 seconds.

## How it works

- Bots are configured in `bots.yaml` and auto-detected by a health check. A bot is *active* only if its check passes.
- `POST /api/ask` (and the MCP tool `ask_bots`) fan the question out **in parallel** to the selected bots, or to all active bots.
- The Claude adapter runs the [Claude Code CLI](https://code.claude.com) in headless mode (`claude -p`) **with all tools disabled**, so it can only answer with text. If the CLI is missing, it can fall back to the Anthropic API when `ANTHROPIC_API_KEY` is set.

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

Supported types: `claude_cli`, `anthropic_api`, `openai_compat` (LM Studio, xAI, OpenAI or any OpenAI-compatible server).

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
- Secrets live in `.secrets/` (git-ignored): `hub_token` and an optional `.env`.

## Em português

O Backroom é um hub local que deixa um assistente (como o Grok Bot) perguntar a vários bots de IA (Claude, LM Studio, Grok, OpenAI) ao mesmo tempo, como um "mecanismo de busca", e receber as respostas lado a lado. A página `/` mostra quais bots estão ativos. As rotas `/api` e `/mcp` exigem o token; não exponha o hub publicamente sem ele.

## License

MIT — see [LICENSE](LICENSE).
