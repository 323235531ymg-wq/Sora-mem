"""Migration: add max_progress to books (float 0.0~1.0, monotonic reading progress).
Idempotent. Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/20260715_add_max_progress.py
"""
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal


async def migrate():
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "ALTER TABLE books ADD COLUMN IF NOT EXISTS max_progress DOUBLE PRECISION NOT NULL DEFAULT 0"
        ))
        await db.commit()
        print("[migration] books.max_progress ready.")


if __name__ == "__main__":
    asyncio.run(migrate())
