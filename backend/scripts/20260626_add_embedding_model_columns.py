"""Migration: add embedding/embedding_model columns to conversations, diary, project_file_chunks.
Idempotent — safe to run multiple times.
Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/20260626_add_embedding_model_columns.py
"""
import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal


async def migrate():
    async with AsyncSessionLocal() as db:
        # conversations: both columns are new
        await db.execute(text("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS embedding vector(1024)"))
        await db.execute(text("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"))
        # diary: embedding exists, only add embedding_model
        await db.execute(text("ALTER TABLE diary ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"))
        # project_file_chunks: embedding exists, only add embedding_model
        await db.execute(text("ALTER TABLE project_file_chunks ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"))
        await db.commit()
        print("[migration] conversations/diary/project_file_chunks: embedding columns added (or already exist)")


if __name__ == "__main__":
    asyncio.run(migrate())
