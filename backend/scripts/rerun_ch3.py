"""Clear ch3 preread flag + AI marks, re-run with the new depth-enhanced prompt."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select, delete, update  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter, Annotation  # noqa: E402
from app.services.book_preread import _preread_with_retry  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        bid = book.id
        await db.execute(delete(Annotation).where(
            Annotation.book_id == bid, Annotation.source == "ai", Annotation.chapter_index == 3
        ))
        await db.execute(update(BookChapter).where(
            BookChapter.book_id == bid, BookChapter.chapter_index == 3
        ).values(preread_at=None))
        await db.commit()
        print("cleared ch3")

    res = await _preread_with_retry(str(bid), 3)
    print(f"preread ch3: {res}\n")

    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        anns = (await db.execute(
            select(Annotation).where(
                Annotation.book_id == book.id, Annotation.source == "ai", Annotation.chapter_index == 3
            ).order_by(Annotation.start_offset)
        )).scalars().all()
        print(f"=== ch3 got {len(anns)} marks (depth check) ===")
        for a in anns:
            note_len = len(a.note or "")
            print(f"\n[@{a.start_offset}] 「{a.anchor_text[:40]}...」  (note len={note_len})")
            print(f"   → {a.note}")


asyncio.run(main())
