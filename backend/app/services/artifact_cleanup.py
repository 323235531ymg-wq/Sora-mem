"""孤儿 artifact 清理（⑫ 技术债，2026-07-17）。

三类孤儿，每天定时扫一次（scheduler 04:35）：
1. 会话已不存在的 artifact 行（正常由 FK CASCADE 处理，这里兜底）；
2. 会话还在、但超过宽限期后没有任何消息引用该 artifact_id 的
   （create_file 流式期间 artifact 先入库、消息后落库，所以必须留宽限期；
   edit/regen 真删了引用消息后留下的就是这类真孤儿）；
3. 磁盘 ARTIFACT_FILES_DIR 里没有对应 artifact_versions.filename 记录的文件
   （写盘成功但入库失败/回滚留下的，或行被级联删掉后留下的文件）。

引用检查用 messages.meta::text LIKE（meta 列是 JSON 非 JSONB，无法用 @>；
单用户小库，LIKE 足够）。宽松判定：meta 里任何地方出现 artifact id 都算被引用，
宁可漏删不可误删。
"""
from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artifact, ArtifactVersion
from app.models.conversation import Conversation
from app.services.artifacts import ARTIFACT_FILES_DIR

# artifact 行入库到消息落库之间存在窗口期（流式回复期间），必须留足宽限
ARTIFACT_ORPHAN_GRACE_HOURS = 48
# 磁盘孤儿文件宽限（写盘到 flush 入库的窗口远小于此）
ARTIFACT_FILE_ORPHAN_GRACE_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)


def _delete_artifact_file(filename: str) -> bool:
    """按文件名删 ARTIFACT_FILES_DIR 下的文件（只取 basename 防路径穿越）。"""
    name = Path(filename or "").name
    if not name:
        return False
    target = (ARTIFACT_FILES_DIR / name).resolve()
    root = ARTIFACT_FILES_DIR.resolve()
    if root not in target.parents:
        return False
    try:
        if target.is_file() and not target.is_symlink():
            target.unlink()
            return True
    except OSError:
        logger.exception("Failed to delete orphan artifact file: %s", target)
    return False


async def _artifact_referenced_by_messages(db: AsyncSession, artifact_id) -> bool:
    result = await db.execute(
        text(
            "SELECT 1 FROM messages "
            "WHERE meta IS NOT NULL AND meta::text LIKE :pat LIMIT 1"
        ),
        {"pat": f"%{artifact_id}%"},
    )
    return result.first() is not None


async def cleanup_orphan_artifacts(
    db: AsyncSession,
    *,
    dry_run: bool = False,
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    grace_cutoff = now - timedelta(hours=ARTIFACT_ORPHAN_GRACE_HOURS)

    arts = (await db.execute(select(Artifact))).scalars().all()
    conv_ids = {a.conversation_id for a in arts}
    existing_conv_ids: set = set()
    if conv_ids:
        rows = await db.execute(
            select(Conversation.id).where(Conversation.id.in_(conv_ids))
        )
        existing_conv_ids = set(rows.scalars().all())

    orphan_arts: list[tuple[Artifact, str]] = []
    for art in arts:
        if art.conversation_id not in existing_conv_ids:
            orphan_arts.append((art, "conversation_gone"))
            continue
        updated_at = art.updated_at
        if updated_at is not None and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=timezone.utc)
        if updated_at is not None and updated_at >= grace_cutoff:
            continue
        if not await _artifact_referenced_by_messages(db, art.id):
            orphan_arts.append((art, "unreferenced"))

    deleted_rows = 0
    deleted_row_files = 0
    orphan_detail: list[dict] = []
    for art, reason in orphan_arts:
        ver_rows = (
            await db.execute(
                select(ArtifactVersion).where(ArtifactVersion.artifact_id == art.id)
            )
        ).scalars().all()
        filenames = [v.filename for v in ver_rows if v.filename]
        orphan_detail.append({
            "artifact_id": str(art.id),
            "base_name": art.base_name,
            "reason": reason,
            "versions": len(ver_rows),
        })
        if dry_run:
            continue
        # 版本行由 FK ondelete=CASCADE 跟随 artifact 删除，显式再删会与级联撞出 SAWarning
        await db.delete(art)
        deleted_rows += 1
        for fname in filenames:
            if _delete_artifact_file(fname):
                deleted_row_files += 1
    if not dry_run and orphan_arts:
        await db.flush()

    # 3) 磁盘孤儿：目录里的文件不在 artifact_versions.filename 集合里
    referenced_files = set(
        (await db.execute(select(ArtifactVersion.filename))).scalars().all()
    )
    disk_scanned = 0
    disk_deleted = 0
    disk_candidates: list[str] = []
    file_cutoff = time.time() - ARTIFACT_FILE_ORPHAN_GRACE_SECONDS
    if ARTIFACT_FILES_DIR.exists():
        for path in ARTIFACT_FILES_DIR.iterdir():
            disk_scanned += 1
            try:
                if path.is_symlink() or not path.is_file():
                    continue
                if path.name in referenced_files:
                    continue
                if path.stat().st_mtime >= file_cutoff:
                    continue
                disk_candidates.append(path.name)
                if not dry_run:
                    path.unlink()
                    disk_deleted += 1
            except OSError:
                logger.exception("Failed to inspect orphan artifact file: %s", path)

    return {
        "dry_run": dry_run,
        "artifacts_total": len(arts),
        "orphan_artifacts": orphan_detail,
        "deleted_artifacts": deleted_rows,
        "deleted_version_files": deleted_row_files,
        "disk_scanned": disk_scanned,
        "disk_orphans": sorted(disk_candidates),
        "disk_deleted": disk_deleted,
    }
