from __future__ import annotations

from datetime import datetime, timezone
import random
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation
from app.models.project import Project
from app.models.diary import Diary
from app.models.memory import Memory
from app.models.moment import Moment
from app.models.daily_signal import DailySignal


SOURCE_BLOCKS = [
    "diary",
    "conversation",
    "memory",
    "health",
    "screen_time",
    "reading",
    "writing",
]


def _iso(value: Any) -> str | None:
    if not value:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _short_text(value: str | None, limit: int = 160) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    return text[:limit] + ("..." if len(text) > limit else "")


async def collect_moment_source_candidates(db: AsyncSession, scope: str = "daily", project_id: Any = None) -> dict[str, dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {
        block: {
            "available": False,
            "base_weight": 1,
            "weight": 1,
            "latest_at": None,
            "preview": None,
            "reason": "no_data",
        }
        for block in SOURCE_BLOCKS
    }

    if scope == "daily":
        diary_result = await db.execute(select(Diary).order_by(Diary.date.desc()).limit(1))
        diary = diary_result.scalar_one_or_none()
    else:
        diary = None
    if diary:
        candidates["diary"].update({
            "available": True,
            "weight": 3,
            "latest_at": _iso(getattr(diary, "date", None) or getattr(diary, "created_at", None)),
            "preview": _short_text(f"{getattr(diary, 'title', '') or ''} {getattr(diary, 'content', '') or ''}"),
            "reason": "latest_diary",
        })

    conv_project_id = None if scope == "daily" else project_id
    conv_result = await db.execute(
        select(Conversation)
        .where(Conversation.project_id == conv_project_id)
        .where(Conversation.summary != None)
        .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
        .limit(1)
    )
    conv = conv_result.scalar_one_or_none()
    if conv and (conv.summary or "").strip():
        candidates["conversation"].update({
            "available": True,
            "weight": 3,
            "latest_at": _iso(conv.updated_at or conv.created_at),
            "preview": _short_text(conv.summary, 220 if scope == "project" else 160),
            "reason": "latest_daily_summary" if scope == "daily" else "latest_project_summary",
        })

    memory_scope_filters = []
    if scope == "daily":
        memory_scope_filters.append(Memory.project_id == None)
    elif project_id is not None:
        memory_scope_filters.append(Memory.project_id == project_id)
    else:
        memory_scope_filters.append(Memory.id == None)

    recent_memory_stmt = (
        select(Memory)
        .where(*memory_scope_filters)
        .where(Memory.content != None)
        .where(Memory.content != "")
        .order_by(Memory.created_at.desc())
        .limit(5)
    )
    hot_memory_stmt = (
        select(Memory)
        .where(*memory_scope_filters)
        .where(Memory.content != None)
        .where(Memory.content != "")
        .order_by(Memory.heat.desc(), Memory.updated_at.desc(), Memory.created_at.desc())
        .limit(5)
    )

    recent_memories = (await db.execute(recent_memory_stmt)).scalars().all()
    hot_memories = (await db.execute(hot_memory_stmt)).scalars().all()

    memory_pool = []
    seen_memory_ids = set()
    for memory in [*recent_memories, *hot_memories]:
        if memory.id in seen_memory_ids:
            continue
        seen_memory_ids.add(memory.id)
        memory_pool.append(memory)

    if memory_pool:
        sample_size = min(3 if scope == "project" else 1, len(memory_pool))
        memories = random.sample(memory_pool, sample_size)
        latest_memory = max(memory_pool, key=lambda memory: memory.created_at or datetime.min.replace(tzinfo=timezone.utc))
        if scope == "project":
            preview = {
                "items": [
                    _short_text(memory.content, 120)
                    for memory in memories
                    if (memory.content or "").strip()
                ]
            }
        else:
            preview = _short_text(memories[0].content)
        candidates["memory"].update({
            "available": True,
            "weight": 3,
            "latest_at": _iso(latest_memory.created_at),
            "preview": preview,
            "reason": "recent_hot_random_project_memories" if scope == "project" else "recent_hot_random_memory",
        })

    if scope == "daily":
        stat_result = await db.execute(
            select(DailySignal).order_by(DailySignal.signal_date.desc()).limit(1)
        )
        stat = stat_result.scalar_one_or_none()
    else:
        stat = None
    if stat:
        health = {
            key: value
            for key, value in {
                "step_count": stat.step_count,
                "sleep_minutes": stat.sleep_minutes,
                "active_minutes": stat.active_minutes,
                "resting_heart_rate": stat.resting_heart_rate,
            }.items()
            if value is not None
        }
        screen_time = {
            key: value
            for key, value in {
                "screen_time_minutes": stat.screen_time_minutes,
                "pickup_count": stat.pickup_count,
            }.items()
            if value not in (None, {})
        }
        if health:
            candidates["health"].update({
                "available": True,
                "weight": 3,
                "latest_at": _iso(stat.updated_at or stat.signal_date),
                "preview": health,
                "reason": "latest_daily_signal_health",
            })
        if screen_time:
            candidates["screen_time"].update({
                "available": True,
                "weight": 3,
                "latest_at": _iso(stat.updated_at or stat.signal_date),
                "preview": screen_time,
                "reason": "latest_daily_signal_screen_time",
            })

    # Reading and writing are placeholders until their backend modules exist.
    if scope == "reading":
        candidates["reading"]["reason"] = "reading_backend_not_ready"
    else:
        candidates["reading"]["reason"] = "out_of_scope"
    if scope == "writing":
        candidates["writing"]["reason"] = "writing_backend_not_ready"
    else:
        candidates["writing"]["reason"] = "out_of_scope"

    recent_result = await db.execute(
        select(Moment.sources_used)
        .where(Moment.sources_used != None)
        .order_by(Moment.created_at.desc())
        .limit(3)
    )
    recent_sources: set[str] = set()
    for row in recent_result.all():
        for source in row[0] or []:
            recent_sources.add(str(source))

    for block, info in candidates.items():
        weight = int(info.get("weight") or 1)
        if info.get("available"):
            weight += 2
        if block in recent_sources:
            weight -= 2
        info["recently_used"] = block in recent_sources
        info["weight"] = max(1, weight)

    return candidates


async def choose_moment_sources(db: AsyncSession, max_sources: int = 1, scope: str = "daily", project_id: Any = None) -> list[str]:
    candidates = await collect_moment_source_candidates(db, scope=scope, project_id=project_id)
    available = [
        (block, info)
        for block, info in candidates.items()
        if info.get("available")
    ]
    if not available:
        return ["proactive"]

    selected: list[str] = []
    pool = available[:]
    count = max(1, min(max_sources, len(pool)))
    for _ in range(count):
        blocks = [item[0] for item in pool]
        weights = [int(item[1].get("weight") or 1) for item in pool]
        chosen = random.choices(blocks, weights=weights, k=1)[0]
        selected.append(chosen)
        pool = [item for item in pool if item[0] != chosen]

    return selected


async def build_moment_source_context(db: AsyncSession, sources_used: list[str], scope: str = "daily", project_id: Any = None) -> str:
    candidates = await collect_moment_source_candidates(db, scope=scope, project_id=project_id)
    lines: list[str] = []
    for source in sources_used:
        info = candidates.get(source)
        if not info or not info.get("available"):
            continue
        preview = info.get("preview")
        lines.append(f"[{source}]")
        lines.append(f"reason: {info.get('reason')}")
        if info.get("latest_at"):
            lines.append(f"latest_at: {info.get('latest_at')}")
        if isinstance(preview, dict):
            for key, value in preview.items():
                lines.append(f"- {key}: {value}")
        else:
            lines.append(str(preview or ""))
        lines.append("")
    return "\n".join(lines).strip()
