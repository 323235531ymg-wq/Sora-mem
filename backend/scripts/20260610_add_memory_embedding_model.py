"""为 memories 表增加 embedding_model 列，并把现有向量标记为当前配置的嵌入模型。

用法（在 ~/sora/backend 下）：
    venv/bin/python scripts/20260610_add_memory_embedding_model.py
可重复执行（幂等）。
"""
import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "ALTER TABLE memories ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(100)"
        ))

        result = await db.execute(text(
            "SELECT value FROM app_settings WHERE key = 'embedding_model'"
        ))
        row = result.fetchone()
        current_model = (row[0] or "").strip() if row else ""

        tagged = 0
        if current_model:
            result = await db.execute(text(
                "UPDATE memories SET embedding_model = :model "
                "WHERE embedding IS NOT NULL AND embedding_model IS NULL"
            ), {"model": current_model})
            tagged = result.rowcount or 0

        await db.commit()
        print(f"done: column ensured; tagged {tagged} existing vectors as '{current_model or '(none)'}'")


if __name__ == "__main__":
    asyncio.run(main())
