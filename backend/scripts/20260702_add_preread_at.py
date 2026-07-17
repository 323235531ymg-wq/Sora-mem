"""Migration: add preread_at to book_chapters (marks chapters already AI-preread).
Idempotent. Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/20260702_add_preread_at.py
"""
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal


async def migrate():
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "ALTER TABLE book_chapters ADD COLUMN IF NOT EXISTS preread_at TIMESTAMPTZ NULL"
        ))
        await db.commit()
        print("[migration] book_chapters.preread_at ready.")


if __name__ == "__main__":
    asyncio.run(migrate())
