"""Test dual-channel search for diary and project_files."""
import httpx
import asyncio

BASE = "http://127.0.0.1:8000"

async def test_diary():
    print("=== Diary Search ===")
    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        for q in ["心情", "开心", "写代码"]:
            r = await c.get("/diary/search", params={"q": q, "limit": 3})
            if r.status_code == 200:
                items = r.json()
                print(f"  q={q}: {len(items)} results")
                for item in items[:2]:
                    title = item.get("title", "") or "(no title)"
                    print(f"    [{item.get('entry_type','?')}] {title[:50]}")
            else:
                print(f"  q={q}: HTTP {r.status_code} - {r.text[:100]}")

async def test_project_files():
    print("\n=== Project Files Search ===")
    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        for q in ["设定", "角色", "主角"]:
            r = await c.get("/project_files/search/", params={"q": q, "limit": 3})
            if r.status_code == 200:
                items = r.json()
                print(f"  q={q}: {len(items)} results")
                for item in items[:2]:
                    fn = item.get("filename", "") or "(no name)"
                    print(f"    [{fn}] chunk#{item.get('chunk_index',0)}: {(item.get('content','') or '')[:60]}")
            else:
                print(f"  q={q}: HTTP {r.status_code} - {r.text[:100]}")

async def main():
    await test_diary()
    await test_project_files()

asyncio.run(main())
