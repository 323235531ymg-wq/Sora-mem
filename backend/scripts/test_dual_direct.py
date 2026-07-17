"""Test dual-channel search by calling router functions directly (bypass HTTP auth)."""
import asyncio
from unittest.mock import AsyncMock
from app.database import AsyncSessionLocal

async def test_diary_search():
    print("=== Diary Search (direct call) ===")
    from app.routers.diary import search_diary
    async with AsyncSessionLocal() as db:
        for q in ["心情", "开心", "写代码"]:
            try:
                result = await search_diary(q=q, limit=3, db=db)
                print(f"  q={q}: {len(result)} results")
                for item in result[:2]:
                    title = item.get("title", "") or "(no title)"
                    print(f"    [{item.get('entry_type','?')}] {title[:60]}")
            except Exception as e:
                print(f"  q={q}: ERROR {e}")

async def test_project_search():
    print("\n=== Project Files Search (direct call) ===")
    from app.routers.project_files import search_project_files
    async with AsyncSessionLocal() as db:
        for q in ["设定", "角色", "主角"]:
            try:
                result = await search_project_files(q=q, limit=3, db=db)
                print(f"  q={q}: {len(result)} results")
                for item in result[:2]:
                    fn = item.get("filename", "") or "(no name)"
                    ct = (item.get("content", "") or "")[:60]
                    print(f"    [{fn}] {ct}")
            except Exception as e:
                print(f"  q={q}: ERROR {e}")

async def main():
    await test_diary_search()
    await test_project_search()

asyncio.run(main())
