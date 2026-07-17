"""Reset 《第三个警察》 preread (old code produced ch0-ch7 with fixed 3-5 + no bg guard),
then re-run ch2 (代译序) + ch3 (第一章) with the new code to sample ①③."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select, delete, update  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter, Annotation  # noqa: E402
from app.services.book_preread import preread_chapter, _mark_range  # noqa: E402

SAMPLE = [2, 3]


def find_book(books):
    return next((b for b in books if "警察" in (b.title or "")), None)


async def main():
    async with AsyncSessionLocal() as db:
        book = find_book((await db.execute(select(Book))).scalars().all())
        if not book:
            print("not found")
            return
        bid = book.id
        n_ai = (await db.execute(
            select(Annotation).where(Annotation.book_id == bid, Annotation.source == "ai")
        )).scalars().all()
        n_user = (await db.execute(
            select(Annotation).where(Annotation.book_id == bid, Annotation.source == "user")
        )).scalars().all()
        print(f"before reset: ai_marks={len(n_ai)} user_marks={len(n_user)} (user marks are kept)")
        await db.execute(delete(Annotation).where(Annotation.book_id == bid, Annotation.source == "ai"))
        await db.execute(update(BookChapter).where(BookChapter.book_id == bid).values(preread_at=None))
        await db.commit()
        print("reset done: cleared all ai marks + preread_at for the whole book\n")

    for idx in SAMPLE:
        res = await preread_chapter(str(bid), idx)
        print(f"preread ch{idx}: {res}")

    async with AsyncSessionLocal() as db:
        book = find_book((await db.execute(select(Book))).scalars().all())
        for idx in SAMPLE:
            ch = (await db.execute(
                select(BookChapter).where(BookChapter.book_id == book.id, BookChapter.chapter_index == idx)
            )).scalar_one()
            lo, hi = _mark_range(ch.content or "")
            anns = (await db.execute(
                select(Annotation).where(
                    Annotation.book_id == book.id, Annotation.source == "ai",
                    Annotation.chapter_index == idx,
                ).order_by(Annotation.start_offset)
            )).scalars().all()
            print(f"\n=== chapter {idx} '{ch.title}' chars={len(ch.content or '')} target={lo}-{hi} → got {len(anns)} marks ===")
            for a in anns:
                print(f"[@{a.start_offset}] 「{a.anchor_text}」\n   → {a.note}")


asyncio.run(main())
