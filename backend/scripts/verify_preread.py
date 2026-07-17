"""Reset test_book preread + re-run, to verify ① dynamic mark count and ③ book-focus."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select, delete, update  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter, Annotation  # noqa: E402
from app.services.book_preread import preread_chapter, _mark_range  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        book = (await db.execute(select(Book).where(Book.title == "test_book"))).scalar_one_or_none()
        if not book:
            books = (await db.execute(select(Book))).scalars().all()
            print("no test_book; books:", [(str(b.id), b.title) for b in books])
            return
        bid = book.id
        chs = (await db.execute(
            select(BookChapter).where(BookChapter.book_id == bid).order_by(BookChapter.chapter_index)
        )).scalars().all()
        print(f"book={book.title} id={bid} chapters={len(chs)} total={book.total_chapters}")
        for c in chs:
            lo, hi = _mark_range(c.content or "")
            print(f"  ch{c.chapter_index} '{c.title}' chars={len(c.content or '')} -> target {lo}-{hi}")
        await db.execute(delete(Annotation).where(Annotation.book_id == bid, Annotation.source == "ai"))
        await db.execute(update(BookChapter).where(BookChapter.book_id == bid).values(preread_at=None))
        await db.commit()
        print("reset done (cleared ai annotations + preread_at)\n")
        chapter_indexes = [c.chapter_index for c in chs]

    for idx in chapter_indexes:
        res = await preread_chapter(str(bid), idx)
        print(f"preread ch{idx}: {res}")

    async with AsyncSessionLocal() as db:
        book = (await db.execute(select(Book).where(Book.title == "test_book"))).scalar_one()
        anns = (await db.execute(
            select(Annotation).where(Annotation.book_id == book.id, Annotation.source == "ai")
            .order_by(Annotation.chapter_index, Annotation.start_offset)
        )).scalars().all()
        print(f"\n=== {len(anns)} AI annotations ===")
        cur = None
        for a in anns:
            if a.chapter_index != cur:
                cur = a.chapter_index
                print(f"\n-- chapter {cur} --")
            print(f"[@{a.start_offset}] 「{a.anchor_text}」\n    → {a.note}")


asyncio.run(main())
