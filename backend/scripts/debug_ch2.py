"""Reproduce ch2 (代译序) LLM call and dump raw output + parse result (no DB write)."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.expanduser("~/sora/backend"))
os.chdir(os.path.expanduser("~/sora/backend"))

from sqlalchemy import select  # noqa: E402
from app.database import AsyncSessionLocal  # noqa: E402
from app.models.book import Book, BookChapter  # noqa: E402
from app.services.book_preread import _build_prompt, _extract_json_array, _mark_range  # noqa: E402
from app.utils.llm import memory_completion  # noqa: E402


async def main():
    async with AsyncSessionLocal() as db:
        book = next(b for b in (await db.execute(select(Book))).scalars().all() if "警察" in (b.title or ""))
        ch = (await db.execute(
            select(BookChapter).where(BookChapter.book_id == book.id, BookChapter.chapter_index == 2)
        )).scalar_one()
        print(f"chars={len(ch.content)} target={_mark_range(ch.content)}")
        prompt = await _build_prompt(db, book, ch)
        raw = await memory_completion(db, [{"role": "user", "content": prompt}], max_tokens=1500)
        print(f"\n=== RAW OUTPUT (len={len(raw or '')}) ===")
        print(raw)
        print("\n=== last 200 chars ===")
        print((raw or "")[-200:])
        arr = _extract_json_array(raw)
        print(f"\n=== parsed: {type(arr).__name__} len={len(arr) if arr else arr} ===")


asyncio.run(main())
