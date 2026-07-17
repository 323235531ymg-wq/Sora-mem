"""See what the LLM actually returned for ch3 with the new deeper prompt."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter  # noqa: E402
from app.services.book_preread import _build_prompt, _extract_json_array  # noqa: E402
from app.utils.llm import memory_completion  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        ch = (await db.execute(
            select(BookChapter).where(BookChapter.book_id == book.id, BookChapter.chapter_index == 3)
        )).scalar_one()
        prompt = await _build_prompt(db, book, ch)
        raw = await memory_completion(db, [{"role": "user", "content": prompt}], max_tokens=1500)
        print(f"=== RAW len={len(raw or '')} ===")
        print(raw[:3000] if raw else "(empty)")
        print("\n=== LAST 500 chars ===")
        print((raw or "")[-500:])
        arr = _extract_json_array(raw)
        if isinstance(arr, list):
            print(f"\n=== parsed: list len={len(arr)} ===")
        else:
            print(f"\n=== parsed: {arr!r} ===")


asyncio.run(main())
