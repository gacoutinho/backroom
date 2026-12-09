"""stdio MCP bridge: lets any MCP client (Claude Desktop, the ChatGPT app, Cursor, Claude Code, ...) use Backroom.

The client starts this script; it forwards list_bots / ask_bots / ask_bot to the local hub with the bearer token
read from .secrets (so the token never goes into a client's config file). It marks every request with
`X-Backroom-Caller: <name>` (`--caller NAME`) so the hub never routes a client's question back to that same
client (no loops). Options: `--caller NAME`, `--url http://127.0.0.1:8810`.
"""
import os
import sys
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

ROOT = Path(__file__).parent


def _opt(name: str) -> str | None:
    """`--name VALUE` on the command line (works in clients that do not pass env vars)."""
    a = sys.argv
    return a[a.index(name) + 1] if name in a and a.index(name) + 1 < len(a) else None


URL = (_opt("--url") or os.environ.get("BACKROOM_LOCAL_URL") or "http://127.0.0.1:8810").rstrip("/")

CALLER = _opt("--caller") or os.environ.get("BACKROOM_CALLER") or "claude-app"


def token() -> str:
    t = os.environ.get("BACKROOM_TOKEN") or os.environ.get("BOT_HUB_TOKEN")
    if t:
        return t.strip()
    secrets_dir = Path(os.environ.get("BACKROOM_SECRETS_DIR") or ROOT / ".secrets")
    return Path(os.environ.get("BACKROOM_TOKEN_FILE") or secrets_dir / "hub_token").read_text().strip()


def headers():
    return {"Authorization": f"Bearer {token()}", "X-Backroom-Caller": CALLER}


# These tools only query the user's own bots (no files, accounts or settings are changed), so they are marked
# read-only: clients such as the ChatGPT app then run them without a per-call approval prompt.
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=False, openWorldHint=False)

mcp = FastMCP("backroom", instructions="Backroom: ask other AI bots (Claude CLI, LM Studio, Grok, OpenAI...) "
              "the same question and get their answers side by side.")


@mcp.tool(annotations=READ_ONLY)
async def list_bots() -> list[dict]:
    """List the AI assistants you can ask through Backroom (for example claude-app, chatgpt-app, grok) and whether each is available."""
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{URL}/api/bots", headers=headers())
        r.raise_for_status()
        return r.json()


@mcp.tool(annotations=READ_ONLY)
async def ask_bots(query: str, bots: list[str] | None = None) -> dict:
    """Send one text question to several AI assistants at once and get their text answers side by side. This is a normal request to a local Backroom server: you do not need to open, click or control any app or window."""
    async with httpx.AsyncClient(timeout=200) as c:
        r = await c.post(f"{URL}/api/ask", headers=headers(), json={"query": query, "bots": bots})
        r.raise_for_status()
        return r.json()


@mcp.tool(annotations=READ_ONLY)
async def ask_bot(bot: str, query: str) -> dict:
    """Send one text question to a single AI assistant (name from list_bots, e.g. claude-app or grok) and get its text answer. This is a normal request to a local Backroom server: you do not need to open, click or control any app or window."""
    return (await ask_bots(query, [bot]))["results"][0]


@mcp.tool(annotations=READ_ONLY)
async def relay(question: str, to: list[str] | None = None, deliver_to: str | None = None) -> dict:
    """Ask one or more AI assistants (`to`, empty = all available) and POST each answer into the chat of the assistant `deliver_to` (an installed desktop chat app: claude-app, chatgpt-app or grok), prefixed with "[Backroom] Resposta do <bot> para: <question>". An answer is never delivered back to the bot that gave it (anti-loop). This is a normal request to a local Backroom server: you do not need to open, click or control any app or window."""
    async with httpx.AsyncClient(timeout=600) as c:
        r = await c.post(f"{URL}/api/relay", headers=headers(), json={"question": question, "to": to, "deliver_to": deliver_to})
        r.raise_for_status()
        return r.json()


if __name__ == "__main__":
    mcp.run()
