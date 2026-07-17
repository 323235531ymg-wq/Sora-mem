"""为 conversation_attachments / draft_attachments 两张附件表增加 image_path 列。

存放原始图片附件的磁盘文件名，供多模态模型直接看图使用（为空表示无原图）。

用法（在 ~/sora/backend 下）：
    venv/bin/python scripts/20260623_add_attachment_image_path.py
可重复执行（幂等）。
"""
import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


async def main() -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(text(
            "ALTER TABLE conversation_attachments "
            "ADD COLUMN IF NOT EXISTS image_path VARCHAR(255)"
        ))
        await db.execute(text(
            "ALTER TABLE draft_attachments "
            "ADD COLUMN IF NOT EXISTS image_path VARCHAR(255)"
        ))
        await db.commit()
        print("done: image_path column ensured on conversation_attachments and draft_attachments")


if __name__ == "__main__":
    asyncio.run(main())
