"""Latency benchmark over MCP (the same path Grok Bot uses). Usage: python scripts/bench.py [runs] [url]"""
import asyncio, json, os, statistics, sys, time
from pathlib import Path
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

ROOT = Path(__file__).resolve().parent.parent
TOKEN = (os.environ.get("BACKROOM_TOKEN") or (ROOT / ".secrets" / "hub_token").read_text()).strip()
URL = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8810/mcp"
RUNS = int(sys.argv[1]) if len(sys.argv) > 1 else 3
Q = "Qual a capital da Austrália? Responda numa frase."


async def main():
    res: dict[str, list[float]] = {}
    focus = []
    async with streamablehttp_client(URL, headers={"Authorization": f"Bearer {TOKEN}"}, timeout=300, sse_read_timeout=400) as (r, w, _):
        async with ClientSession(r, w) as s:
            await s.initialize()

            async def timed(key, tool, args):
                t = time.monotonic()
                out = await s.call_tool(tool, args)
                dt = time.monotonic() - t
                data = json.loads(out.content[0].text) if out.content else {}
                res.setdefault(key, []).append(dt)
                return data

            for _ in range(RUNS):
                await timed("list_bots", "list_bots", {})
                for bot in ("claude", "claude-app", "chatgpt-app"):
                    d = await timed(f"ask_bot {bot}", "ask_bot", {"bot": bot, "query": Q})
                    if d.get("error"):
                        print(bot, "ERROR", d["error"])
                    if d.get("focus"):
                        focus.append((bot, d["focus"]["target_ever_frontmost"], d["focus"]["before"], d["focus"]["after"]))
                d = await timed("ask_bots (all active)", "ask_bots", {"query": Q})
                for x in d["results"]:
                    if x.get("error"):
                        print("ask_bots", x["bot"], "ERROR", x["error"])
                    if x.get("focus"):
                        focus.append(("ask_bots/" + x["bot"], x["focus"]["target_ever_frontmost"], x["focus"]["before"], x["focus"]["after"]))
    print(f"{'call':26} {'median s':>9} {'min':>6} {'max':>6}  n")
    for k, v in res.items():
        print(f"{k:26} {statistics.median(v):9.2f} {min(v):6.2f} {max(v):6.2f}  {len(v)}")
    print("focus:", all(not f[1] for f in focus) and "target_ever_frontmost=false in all", len(focus), "queries")
    for f in focus:
        print("  ", f)


asyncio.run(main())
