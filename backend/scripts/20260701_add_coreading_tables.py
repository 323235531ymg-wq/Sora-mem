"""Migration: create co-reading tables (books, book_chapters, annotations, annotation_comments).
Idempotent — uses metadata.create_all(checkfirst=True), safe to run multiple times.
Run: cd ~/sora/backend && PYTHONPATH=. ./venv/bin/python scripts/20260701_add_coreading_tables.py
"""
import asyncio

from app.database import engine, Base
import app.models  # noqa: F401  ensure all models are registered on Base.metadata
from app.models.book import Book, BookChapter, Annotation, AnnotationComment


async def migrate():
    tables = [
        Book.__table__,
        BookChapter.__table__,
        Annotation.__table__,
        AnnotationComment.__table__,
    ]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables, checkfirst=True)
    print("[migration] co-reading tables ready: books, book_chapters, annotations, annotation_comments")


if __name__ == "__main__":
    asyncio.run(migrate())
