import asyncio
import os
import sys
sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Book))).scalars().all()
        for b in rows:
            print(f"title={b.title!r}\n  author={b.author!r}\n  tags={b.tags!r}\n  meta={b.meta!r}\n")


asyncio.run(main())
