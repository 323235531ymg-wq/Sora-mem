"""Read-only deployment preflight for the 2026-07-17 integrity migration."""
import asyncio

from sqlalchemy import text

from app.database import engine


async def main() -> None:
    async with engine.connect() as connection:
        duplicate_count = (await connection.execute(text("""
            SELECT count(*)
            FROM (
                SELECT book_id, chapter_index
                FROM book_chapters
                GROUP BY book_id, chapter_index
                HAVING count(*) > 1
            ) AS duplicates
        """))).scalar_one()
        diary_tasks_table = (await connection.execute(
            text("SELECT to_regclass('public.diary_generation_tasks')")
        )).scalar_one_or_none()
        alembic_table = (await connection.execute(
            text("SELECT to_regclass('public.alembic_version')")
        )).scalar_one_or_none()
    await engine.dispose()
    print(f"duplicate_book_chapters={duplicate_count}")
    print(f"diary_tasks_table={diary_tasks_table or 'absent'}")
    print(f"alembic_table={alembic_table or 'absent'}")
    if duplicate_count:
        raise SystemExit("cannot add chapter uniqueness constraint while duplicates exist")


if __name__ == "__main__":
    asyncio.run(main())
