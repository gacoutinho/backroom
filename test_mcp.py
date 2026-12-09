import asyncio, os, sys, json
from pathlib import Path
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
URL = sys.argv[1] if len(sys.argv) > 1 else (os.environ.get("BACKROOM_URL") or os.environ.get("BOT_HUB_URL") or "http://localhost:8810/mcp")
tok = os.environ.get("BACKROOM_TOKEN") or os.environ.get("BOT_HUB_TOKEN") or (Path(__file__).parent / ".secrets/hub_token").read_text().strip()
async def main():
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {tok}"}) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()
            print("tools:", [t.name for t in (await s.list_tools()).tools])
            for name, args in [("list_bots", {}), ("ask_bots", {"query": "qual a capital da Austrália?"}), ("ask_bot", {"bot": "claude", "query": "2+2?"})]:
                res = await s.call_tool(name, args)
                print(name, "->", json.dumps(res.structuredContent or [c.text for c in res.content], ensure_ascii=False)[:600])
asyncio.run(main())
