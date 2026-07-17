"""Test recall_memory_source with direct source search."""
import asyncio
from app.mcp_servers.memory_server import recall_memory_source

async def test():
    for q in ["心情", "代码", "开心"]:
        result = await recall_memory_source(query=q, limit=3)
        ok = result.get("ok", False)
        count = result.get("count", 0)
        reason = result.get("reason", "")
        print(f"\nquery={q}: ok={ok} count={count} reason={reason}")
        for item in result.get("items", [])[:2]:
            mem = (item.get("memory_content", "") or "")[:60]
            quote = (item.get("quote", "") or "")[:60]
            print(f"  memory: {mem}")
            if quote:
                print(f"  quote:  {quote}")

asyncio.run(test())
