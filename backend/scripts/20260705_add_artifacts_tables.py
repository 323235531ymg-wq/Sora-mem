"""为 Artifact 画布阶段4a 新建 artifacts 和 artifact_versions 两张表。

- artifacts：每个 artifact 一行（归属会话，记录 base_name/extension/当前版本号）
- artifact_versions：每次落盘一行（version 单调递增，记 word_count/line_count/created_by）

用法（在 ~/sora/backend 下）：
    PYTHONPATH=. venv/bin/python scripts/20260705_add_artifacts_tables.py
可重复执行（幂等）。
"""
import asyncio

from sqlalchemy import text

from app.database import AsyncSessionLocal


CREATE_ARTIFACTS = """
CREATE TABLE IF NOT EXISTS artifacts (
    id UUID PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    base_name VARCHAR(255) NOT NULL,
    extension VARCHAR(32) NOT NULL DEFAULT '',
    current_version INTEGER NOT NULL DEFAULT 1,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""

CREATE_ARTIFACT_VERSIONS = """
CREATE TABLE IF NOT EXISTS artifact_versions (
    id UUID PRIMARY KEY,
    artifact_id UUID NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    filename VARCHAR(511) NOT NULL,
    word_count INTEGER NOT NULL DEFAULT 0,
    line_count INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    created_by VARCHAR(16) NOT NULL DEFAULT 'ai',
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
)
"""

INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_artifacts_conversation_id ON artifacts (conversation_id)",
    "CREATE INDEX IF NOT EXISTS ix_artifacts_updated_at ON artifacts (updated_at)",
    "CREATE INDEX IF NOT EXISTS ix_artifact_versions_artifact_id ON artifact_versions (artifact_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_artifact_versions_artifact_version ON artifact_versions (artifact_id, version)",
]


async def main() -> None:
    async with AsyncSessionLocal() as db:
        await db.execute(text(CREATE_ARTIFACTS))
        await db.execute(text(CREATE_ARTIFACT_VERSIONS))
        for stmt in INDEXES:
            await db.execute(text(stmt))
        await db.commit()
        print("done: artifacts + artifact_versions tables ensured")


if __name__ == "__main__":
    asyncio.run(main())
