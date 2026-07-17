import asyncio
from app.database import AsyncSessionLocal
from app.utils.memory_maintenance import backfill_memory_source_embeddings

async def main():
    total = 0
    batch = 0
    while True:
        batch += 1
        async with AsyncSessionLocal() as db:
            result = await backfill_memory_source_embeddings(db, batch_limit=20)
            await db.commit()
            checked = result.get("checked", 0)
            updated = result.get("updated", 0)
            skipped = result.get("skipped", 0)
            total += updated
            if checked > 0:
                print(f"  batch {batch}: checked={checked} updated={updated} skipped={skipped}")
            if checked == 0:
                break
    print(f"done: total updated={total}")

asyncio.run(main())
