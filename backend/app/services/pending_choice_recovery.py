"""选择卡片 resuming 卡死回收（2026-07-17 审查修复）。

resume-choice 端点把 pending_choice.status 置为 "resuming" 后开始续跑；
若续跑中途进程重启/崩溃（比如正好赶上部署），producer 里的
restore_pending_after_failure 没机会执行，状态永远卡在 "resuming"，
这张卡片再也无法回答（端点对非 pending 一律 409）。

此任务每 5 分钟扫一次：resuming 超过 15 分钟视为死流，复位回 "pending"
（答案清空、resume_token 摘掉），前端 5s 轮询拉到后卡片恢复可答。
正常续跑（工具循环+最终回答）远短于 15 分钟，不会误伤活流。
"""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Message

RESUMING_STALE_MINUTES = 15


async def recover_stale_resuming_choices(
    db: AsyncSession,
    *,
    stale_after_minutes: int = RESUMING_STALE_MINUTES,
) -> dict[str, object]:
    # meta 是 JSON 列（非 JSONB），先 ::text LIKE 粗筛再 Python 精判
    rows = await db.execute(
        text(
            "SELECT id FROM messages "
            "WHERE role = 'assistant' AND meta IS NOT NULL "
            "AND meta::text LIKE '%resuming%'"
        )
    )
    candidate_ids = [row[0] for row in rows]
    now = datetime.now(timezone.utc)
    recovered: list[str] = []

    for msg_id in candidate_ids:
        msg = await db.get(Message, msg_id)
        if msg is None:
            continue
        meta = copy.deepcopy(msg.meta or {})
        pc = meta.get("pending_choice") or {}
        if pc.get("status") != "resuming":
            continue
        started_raw = str(pc.get("resume_started_at") or "")
        started = None
        try:
            started = datetime.fromisoformat(started_raw)
        except ValueError:
            pass
        if started is not None and started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        # 时间戳缺失/坏掉也视为死流（正常流程一定写了 resume_started_at）
        if started is not None and now - started < timedelta(minutes=stale_after_minutes):
            continue

        pc = copy.deepcopy(pc)
        pc["status"] = "pending"
        for choice in pc.get("choices") or []:
            if isinstance(choice, dict):
                choice["answer"] = None
        pc.pop("resume_token", None)
        pc.pop("resume_started_at", None)
        meta["pending_choice"] = pc
        msg.meta = meta
        recovered.append(str(msg_id))

    return {"scanned": len(candidate_ids), "recovered": recovered}
