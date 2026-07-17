from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Memory

MEMORY_ACTIVE_LIMITS = {"daily": 49, "project": 29}
MEMORY_LOCKED_ACTIVE_LIMITS = {"daily": 34, "project": 14}


def is_consolidated_memory(mem: Memory) -> bool:
    tags = mem.tags or []
    return (
        (mem.category or "") == "consolidated"
        or (mem.source or "") == "consolidation"
        or "consolidated" in tags
    )


def memory_display_score(mem: Memory, now: datetime) -> float:
    heat = max(0.0, min(float(mem.heat or 0.0), 1.0))
    active_at = mem.last_active or mem.updated_at or mem.created_at
    if not active_at:
        return heat * 0.75
    if active_at.tzinfo is None:
        active_at = active_at.replace(tzinfo=timezone.utc)
    age_days = max(0.0, (now - active_at).total_seconds() / 86400)
    recent_active_bonus = 2.718281828459045 ** (-age_days / 14)
    return heat * 0.75 + recent_active_bonus * 0.25


def memory_sort_key(mem: Memory, now: datetime) -> tuple:
    created_at = mem.created_at or datetime.min.replace(tzinfo=timezone.utc)
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return (
        1 if mem.locked else 0,
        memory_display_score(mem, now),
        created_at.timestamp(),
        str(mem.id or ""),
    )


def sort_memory_rows(rows: list[tuple[Memory, str | None]], now: datetime) -> list[tuple[Memory, str | None]]:
    return sorted(rows, key=lambda row: memory_sort_key(row[0], now), reverse=True)


async def sync_memory_archive_state(db: AsyncSession) -> bool:
    """Re-evaluate which memories stay active per scope cap. Called after
    writes (create/update/delete/save) and after the daily decay job; the
    list endpoint no longer runs this on every read."""
    result = await db.execute(select(Memory))
    memories = result.scalars().all()
    if not memories:
        return False

    now = datetime.now(timezone.utc)
    changed = False
    daily = [mem for mem in memories if mem.project_id is None]
    project_ids = {mem.project_id for mem in memories if mem.project_id is not None}
    groups = [("daily", daily)] + [
        ("project", [mem for mem in memories if mem.project_id == project_id])
        for project_id in project_ids
    ]

    for scope, group in groups:
        cap = MEMORY_ACTIVE_LIMITS[scope]
        locked_active_count = sum(1 for mem in group if mem.locked and not mem.archived)
        slots = max(cap - locked_active_count, 0)
        candidates = [mem for mem in group if not mem.locked]
        non_consolidated = [mem for mem in candidates if not is_consolidated_memory(mem)]
        consolidated = [mem for mem in candidates if is_consolidated_memory(mem)]
        ordered_non_consolidated = sorted(non_consolidated, key=lambda mem: memory_sort_key(mem, now), reverse=True)
        ordered_consolidated = sorted(consolidated, key=lambda mem: memory_sort_key(mem, now), reverse=True)

        if len(ordered_non_consolidated) >= slots:
            desired_active = ordered_non_consolidated[:slots]
        else:
            desired_active = ordered_non_consolidated + ordered_consolidated[: slots - len(ordered_non_consolidated)]

        desired_ids = {mem.id for mem in desired_active}
        for mem in candidates:
            should_archive = mem.id not in desired_ids
            if bool(mem.archived) == should_archive:
                continue
            mem.archived = should_archive
            mem.archived_at = now if should_archive else None
            mem.archive_reason = "auto_limit" if should_archive else None
            changed = True

    if changed:
        await db.flush()
    return changed

MEMORY_CONSOLIDATED_LIMITS = {"daily": 75, "project": 45}
MEMORY_TOTAL_DISPLAY_LIMIT = 510


async def evict_excess_consolidated_memories(db: AsyncSession) -> dict:
    """Hard-delete the coldest archived consolidated memories when the
    consolidated count exceeds the per-scope cap (daily 75 / project 45),
    then apply a final global safety cap by deleting the lowest-ranked project
    consolidated memories according to the memory page display order.

    Only archived memories are deleted, so the main page is never affected.
    Locked memories are never consolidated and never archived, so they are
    naturally excluded from the per-scope pass. The global safety cap may delete
    active project consolidated memories, but never locked memories.
    """
    result = await db.execute(select(Memory))
    memories = result.scalars().all()
    if not memories:
        return {"deleted": 0}

    now = datetime.now(timezone.utc)
    daily = [m for m in memories if m.project_id is None]
    project_ids = {m.project_id for m in memories if m.project_id is not None}
    groups = [("daily", daily)] + [
        ("project", [m for m in memories if m.project_id == pid])
        for pid in project_ids
    ]

    total_deleted = 0
    details = []
    deleted_ids = set()

    for scope, group in groups:
        cap = MEMORY_CONSOLIDATED_LIMITS[scope]
        consolidated = [m for m in group if is_consolidated_memory(m)]
        if len(consolidated) <= cap:
            continue

        excess = len(consolidated) - cap
        archived_consolidated = [m for m in consolidated if m.archived]
        archived_consolidated.sort(key=lambda m: memory_sort_key(m, now))
        to_delete = archived_consolidated[:excess]

        for mem in to_delete:
            await db.delete(mem)
            total_deleted += 1
            deleted_ids.add(mem.id)

        if to_delete:
            details.append(f"{scope}({len(consolidated)}->{len(consolidated)-len(to_delete)})")

    remaining_memories = [mem for mem in memories if mem.id not in deleted_ids]
    if len(remaining_memories) > MEMORY_TOTAL_DISPLAY_LIMIT:
        excess = len(remaining_memories) - MEMORY_TOTAL_DISPLAY_LIMIT
        project_consolidated = [
            mem for mem in remaining_memories
            if mem.project_id is not None
            and not mem.locked
            and is_consolidated_memory(mem)
        ]
        project_consolidated.sort(key=lambda mem: memory_sort_key(mem, now))
        to_delete = project_consolidated[:excess]

        for mem in to_delete:
            await db.delete(mem)
            total_deleted += 1
            deleted_ids.add(mem.id)

        if to_delete:
            details.append(
                f"global_project_consolidated({len(remaining_memories)}->{len(remaining_memories)-len(to_delete)})"
            )

    if total_deleted:
        await db.flush()

    return {"deleted": total_deleted, "details": details}
