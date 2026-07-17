"""One-shot: apply clean_book_title() to every existing book title."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book  # noqa: E402
from app.services.book_import import clean_book_title  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(select(Book))).scalars().all()
        for b in rows:
            new = clean_book_title(b.title, b.author)
            if new != b.title:
                print(f"{b.title!r}  →  {new!r}")
                b.title = new
        await db.commit()
    print("done")


asyncio.run(main())
