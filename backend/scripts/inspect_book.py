"""Inspect 《第三个警察》: chapter lengths + target mark counts, then preread first 2 chapters."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter, Annotation  # noqa: E402
from app.services.book_preread import preread_chapter, _mark_range  # noqa: E402


def find_book(books):
    return next((b for b in books if "警察" in (b.title or "")), None)


async def main():
    async with AsyncSessionLocal() as db:
        books = (await db.execute(select(Book))).scalars().all()
        print("all books:", [(b.title, b.total_chapters) for b in books])
        book = find_book(books)
        if not book:
            print("《第三个警察》not found")
            return
        bid = book.id
        chs = (await db.execute(
            select(BookChapter).where(BookChapter.book_id == bid).order_by(BookChapter.chapter_index)
        )).scalars().all()
        print(f"\nbook={book.title} chapters={len(chs)}")
        for c in chs[:15]:
            lo, hi = _mark_range(c.content or "")
            done = "done" if c.preread_at else "-"
            print(f"  ch{c.chapter_index} '{(c.title or '')[:22]}' chars={len(c.content or '')} target={lo}-{hi} preread={done}")
        idxs = [c.chapter_index for c in chs]

    for idx in idxs[:2]:
        res = await preread_chapter(str(bid), idx)
        print(f"preread ch{idx}: {res}")

    async with AsyncSessionLocal() as db:
        books = (await db.execute(select(Book))).scalars().all()
        book = find_book(books)
        anns = (await db.execute(
            select(Annotation).where(
                Annotation.book_id == book.id, Annotation.source == "ai",
                Annotation.chapter_index.in_(idxs[:2]),
            ).order_by(Annotation.chapter_index, Annotation.start_offset)
        )).scalars().all()
        print(f"\n=== {len(anns)} AI annotations (first 2 chapters) ===")
        cur = None
        for a in anns:
            if a.chapter_index != cur:
                cur = a.chapter_index
                print(f"\n-- chapter {cur} --")
            print(f"[@{a.start_offset}] 「{a.anchor_text}」\n   → {a.note}")


asyncio.run(main())
