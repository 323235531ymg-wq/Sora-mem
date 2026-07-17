"""Migration: add embedding + embedding_model columns to moments table.
Idempotent — safe to run multiple times.
Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/20260626_add_moment_embedding.py
"""
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal


async def migrate():
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "ALTER TABLE moments ADD COLUMN IF NOT EXISTS embedding vector(1024)"
        ))
        await db.execute(text(
            "ALTER TABLE moments ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"
        ))
        await db.commit()
        print("[migration] moments: embedding + embedding_model columns added (or already exist)")


if __name__ == "__main__":
    asyncio.run(migrate())
