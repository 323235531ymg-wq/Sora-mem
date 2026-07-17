"""Sanity-check category endpoints hit the DB correctly (no HTTP layer needed)."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from app.database import AsyncSessionLocal  # noqa: E402
from app.routers.books import list_categories, create_category, delete_category, rename_category, CategoryCreate, CategoryRename  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        r = await list_categories(db)
        print("initial:", r)
        r = await create_category(CategoryCreate(name="小说"), db)
        print("created:", r)
        r = await list_categories(db)
        print("after create:", r)
        r = await rename_category("小说", CategoryRename(new_name="Fiction"), db)
        print("renamed:", r)
        r = await list_categories(db)
        print("after rename:", r)
        r = await delete_category("Fiction", db)
        print("deleted:", r)
        r = await list_categories(db)
        print("after delete:", r)


asyncio.run(main())
