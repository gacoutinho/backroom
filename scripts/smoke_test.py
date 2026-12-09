"""Smoke test over MCP (the same path an agent uses).  python scripts/smoke_test.py [mcp-url]

Lists the tools and bots, then asks every active bot one question. The token is read from
BACKROOM_TOKEN or .secrets/hub_token and never printed.
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parent.parent
URL = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BACKROOM_URL", "http://127.0.0.1:8810/mcp")
TOKEN = (os.environ.get("BACKROOM_TOKEN") or (ROOT / ".secrets" / "hub_token").read_text()).strip()


async def main() -> int:
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=300, sse_read_timeout=400) as (r, w, _), \
            ClientSession(r, w) as s:
        await s.initialize()
        print("tools:", [t.name for t in (await s.list_tools()).tools])
        bots = (await s.call_tool("list_bots", {})).structuredContent["result"]
        for b in bots:
            print(f"  {'ON ' if b['active'] else 'off'} {b['name']:12} {b['reason']}")
        res = json.loads((await s.call_tool("ask_bots", {"query": "What is the capital of Australia? One sentence."})).content[0].text)
        failed = 0
        for x in res["results"]:
            print(f"- {x['bot']} ({x['latency_ms']} ms): {(x['answer'] or x['error'] or '')[:200]!r}")
            failed += bool(x["error"])
        return 1 if failed else 0


sys.exit(asyncio.run(main()))
