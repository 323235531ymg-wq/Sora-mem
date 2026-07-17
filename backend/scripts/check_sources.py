import asyncio
from sqlalchemy import text
from app.database import AsyncSessionLocal

async def check():
    async with AsyncSessionLocal() as db:
        r = await db.execute(text("SELECT count(*) AS total FROM memory_sources"))
        total = r.scalar()
        r2 = await db.execute(text("SELECT count(*) FROM memory_sources WHERE capture_status = 'complete'"))
        complete = r2.scalar()
        r3 = await db.execute(text("SELECT count(*) FROM memory_sources WHERE context_text != '' AND context_text IS NOT NULL"))
        has_text = r3.scalar()
        print(f"total={total}  complete={complete}  has_context_text={has_text}")

asyncio.run(check())
