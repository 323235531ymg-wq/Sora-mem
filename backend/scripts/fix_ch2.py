"""Clear ch2's stale preread flag (it was marked done with 0 marks) and re-run it."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select, update  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter, Annotation  # noqa: E402
from app.services.book_preread import preread_chapter  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        bid = book.id
        await db.execute(update(BookChapter).where(
            BookChapter.book_id == bid, BookChapter.chapter_index == 2
        ).values(preread_at=None))
        await db.commit()
        print("cleared ch2 preread_at")

    res = await preread_chapter(str(bid), 2)
    print("preread ch2:", res)

    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        anns = (await db.execute(
            select(Annotation).where(
                Annotation.book_id == book.id, Annotation.source == "ai", Annotation.chapter_index == 2
            ).order_by(Annotation.start_offset)
        )).scalars().all()
        print(f"\n=== ch2 now has {len(anns)} marks ===")
        for a in anns:
            print(f"[@{a.start_offset}] 「{a.anchor_text}」\n   → {a.note}")


asyncio.run(main())
