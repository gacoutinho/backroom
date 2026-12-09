"""stdio MCP bridge so the Claude desktop app can use Backroom too (two-way).

Claude Desktop starts this script; it forwards list_bots / ask_bots / ask_bot to the local hub
with the bearer token read from .secrets (so the token never goes into Claude's config file)
and marks itself with  X-Backroom-Caller: claude-app , so the hub never routes a question from
Claude.app back to Claude.app (no loops).
"""
import os
from pathlib import Path

import httpx
from mcp.server.fastmcp import FastMCP

ROOT = Path(__file__).parent
URL = (os.environ.get("BACKROOM_LOCAL_URL") or "http://127.0.0.1:8810").rstrip("/")
CALLER = os.environ.get("BACKROOM_CALLER") or "claude-app"


def token() -> str:
    t = os.environ.get("BACKROOM_TOKEN") or os.environ.get("BOT_HUB_TOKEN")
    if t:
        return t.strip()
    secrets_dir = Path(os.environ.get("BACKROOM_SECRETS_DIR") or ROOT / ".secrets")
    return Path(os.environ.get("BACKROOM_TOKEN_FILE") or secrets_dir / "hub_token").read_text().strip()


def headers():
    return {"Authorization": f"Bearer {token()}", "X-Backroom-Caller": CALLER}


mcp = FastMCP("backroom", instructions="Backroom: ask other AI bots (Claude CLI, LM Studio, Grok, OpenAI...) "
              "the same question and get their answers side by side.")


@mcp.tool()
async def list_bots() -> list[dict]:
    """List the Backroom bots and whether each is active."""
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{URL}/api/bots", headers=headers())
        r.raise_for_status()
        return r.json()


@mcp.tool()
async def ask_bots(query: str, bots: list[str] | None = None) -> dict:
    """Ask all active bots (or the listed ones) in parallel; answers come back side by side."""
    async with httpx.AsyncClient(timeout=200) as c:
        r = await c.post(f"{URL}/api/ask", headers=headers(), json={"query": query, "bots": bots})
        r.raise_for_status()
        return r.json()


@mcp.tool()
async def ask_bot(bot: str, query: str) -> dict:
    """Ask a single bot by name (see list_bots)."""
    return (await ask_bots(query, [bot]))["results"][0]


if __name__ == "__main__":
    mcp.run()
