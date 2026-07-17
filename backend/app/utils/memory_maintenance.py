from __future__ import annotations

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.memory import Memory
from app.models.moment import Moment
from app.models.conversation import Conversation
from app.models.diary import Diary
from app.models.project_file import ProjectFileChunk
from app.utils.embedding import get_embedding_and_model
from app.utils.memory_errors import log_memory_error


ACTIVE_HALF_LIFE_DAYS = 14
CONSOLIDATED_HALF_LIFE_DAYS = 42
ACTIVE_HEAT_FLOOR = 0.08
CONSOLIDATED_HEAT_FLOOR = 0.18
LOCKED_HEAT = 1.0
EMBEDDING_BACKFILL_BATCH = 20
EXPECTED_EMBEDDING_DIM = 1024


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(value, high))


def is_consolidated(memory: Memory) -> bool:
    tags = set(memory.tags or [])
    return (
        memory.category == "consolidated"
        or (memory.source or "") == "consolidation"
        or "consolidated" in tags
        or "auto_consolidated" in tags
        or "manual_consolidated" in tags
    )


def decay_profile(memory: Memory) -> tuple[int, float]:
    if is_consolidated(memory):
        return CONSOLIDATED_HALF_LIFE_DAYS, CONSOLIDATED_HEAT_FLOOR
    return ACTIVE_HALF_LIFE_DAYS, ACTIVE_HEAT_FLOOR


def emotion_slowdown(memory: Memory) -> float:
    mood_score = clamp(float(memory.mood_score if memory.mood_score is not None else 0.5), 0.0, 1.0)
    arousal = clamp(float(memory.arousal if memory.arousal is not None else 0.3), 0.0, 1.0)
    mood_strength = abs(mood_score - 0.5) * 2.0
    return 1.0 + arousal * 0.25 + mood_strength * 0.15


def daily_decay_step(memory: Memory) -> float:
    """One day's worth of decay, applied incrementally.

    The daily job multiplies current heat by 0.5 ** (1 / half_life) exactly
    once per day. Unlike the old decay_heat(), this never re-applies the full
    elapsed-time decay on top of an already-decayed value.
    """
    current_heat = clamp(float(memory.heat if memory.heat is not None else 1.0), 0.0, 1.0)
    half_life_days, floor = decay_profile(memory)
    half_life_days = max(1.0, half_life_days * emotion_slowdown(memory))
    return max(floor, current_heat * (0.5 ** (1.0 / half_life_days)))


async def run_daily_memory_decay(db: AsyncSession) -> dict:
    """Apply one day of heat decay to every memory. Scheduled once per day;
    this is the only heat-decay entry point."""
    result = await db.execute(select(Memory))
    memories = result.scalars().all()

    updated_heat = 0
    locked_count = 0

    for memory in memories:
        if memory.locked:
            locked_count += 1
            if memory.heat != LOCKED_HEAT:
                memory.heat = LOCKED_HEAT
                updated_heat += 1
            continue

        next_heat = daily_decay_step(memory)
        if memory.heat != next_heat:
            memory.heat = next_heat
            updated_heat += 1

    await db.flush()
    return {
        "checked": len(memories),
        "updated_heat": updated_heat,
        "locked": locked_count,
    }


async def backfill_memory_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed memories whose vector is missing or was produced by a
    different embedding model. Runs hourly so a temporary embedding outage
    or a model switch heals itself in the background."""
    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    stmt = (
        select(Memory)
        .where(
            or_(
                Memory.embedding == None,
                Memory.embedding_model == None,
                Memory.embedding_model != current_model,
            )
        )
        .order_by(Memory.created_at.asc())
        .limit(max(1, batch_limit))
    )
    result = await db.execute(stmt)
    memories = result.scalars().all()

    updated = 0
    skipped = 0
    for memory in memories:
        text = (memory.content or "").strip()
        if not text:
            skipped += 1
            continue

        embedding, model = await get_embedding_and_model(text)
        if embedding is None:
            log_memory_error("embedding_backfill_failed", {"memory_id": str(memory.id)})
            skipped += 1
            continue

        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("embedding_dimension_mismatch", {
                "memory_id": str(memory.id),
                "model": model,
                "dimension": len(embedding),
                "expected": EXPECTED_EMBEDDING_DIM,
            })
            # 模型配置错误，整批中止，避免反复打无效请求。
            break

        memory.embedding = embedding
        memory.embedding_model = model
        updated += 1

    await db.flush()
    return {"checked": len(memories), "updated": updated, "skipped": skipped, "model": current_model}


async def backfill_moment_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed moments whose vector is missing or was produced by a
    different embedding model."""
    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    stmt = (
        select(Moment)
        .where(
            or_(
                Moment.embedding == None,
                Moment.embedding_model == None,
                Moment.embedding_model != current_model,
            )
        )
        .order_by(Moment.created_at.asc())
        .limit(max(1, batch_limit))
    )
    result = await db.execute(stmt)
    moments = result.scalars().all()

    updated = 0
    skipped = 0
    for moment in moments:
        content = (moment.content or "").strip()
        if not content:
            skipped += 1
            continue

        embedding, model = await get_embedding_and_model(content)
        if embedding is None:
            log_memory_error("moment_embedding_backfill_failed", {"moment_id": str(moment.id)})
            skipped += 1
            continue

        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("moment_embedding_dimension_mismatch", {
                "moment_id": str(moment.id),
                "model": model,
                "dimension": len(embedding),
                "expected": EXPECTED_EMBEDDING_DIM,
            })
            break

        moment.embedding = embedding
        moment.embedding_model = model
        updated += 1

    await db.flush()
    return {"checked": len(moments), "updated": updated, "skipped": skipped, "model": current_model}


async def backfill_conversation_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed conversation summaries whose vector is missing or stale."""
    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    stmt = (
        select(Conversation)
        .where(Conversation.summary.isnot(None))
        .where(
            or_(
                Conversation.embedding == None,
                Conversation.embedding_model == None,
                Conversation.embedding_model != current_model,
            )
        )
        .order_by(Conversation.created_at.asc())
        .limit(max(1, batch_limit))
    )
    result = await db.execute(stmt)
    conversations = result.scalars().all()

    updated = 0
    skipped = 0
    for conv in conversations:
        text_content = (conv.summary or "").strip()
        if not text_content:
            skipped += 1
            continue
        embedding, model = await get_embedding_and_model(text_content)
        if embedding is None:
            skipped += 1
            continue
        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("conversation_embedding_dimension_mismatch", {
                "conversation_id": str(conv.id), "model": model,
                "dimension": len(embedding), "expected": EXPECTED_EMBEDDING_DIM,
            })
            break
        conv.embedding = embedding
        conv.embedding_model = model
        updated += 1

    await db.flush()
    return {"checked": len(conversations), "updated": updated, "skipped": skipped, "model": current_model}


async def backfill_diary_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed diary entries whose vector is missing or stale."""
    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    stmt = (
        select(Diary)
        .where(
            or_(
                Diary.embedding == None,
                Diary.embedding_model == None,
                Diary.embedding_model != current_model,
            )
        )
        .order_by(Diary.created_at.asc())
        .limit(max(1, batch_limit))
    )
    result = await db.execute(stmt)
    entries = result.scalars().all()

    updated = 0
    skipped = 0
    for entry in entries:
        text_content = (entry.content or "").strip()
        if not text_content:
            skipped += 1
            continue
        embedding, model = await get_embedding_and_model(text_content)
        if embedding is None:
            skipped += 1
            continue
        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("diary_embedding_dimension_mismatch", {
                "diary_id": str(entry.id), "model": model,
                "dimension": len(embedding), "expected": EXPECTED_EMBEDDING_DIM,
            })
            break
        entry.embedding = embedding
        entry.embedding_model = model
        updated += 1

    await db.flush()
    return {"checked": len(entries), "updated": updated, "skipped": skipped, "model": current_model}


async def backfill_project_file_chunk_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed project file chunks whose vector is missing or stale."""
    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    stmt = (
        select(ProjectFileChunk)
        .where(
            or_(
                ProjectFileChunk.embedding == None,
                ProjectFileChunk.embedding_model == None,
                ProjectFileChunk.embedding_model != current_model,
            )
        )
        .order_by(ProjectFileChunk.created_at.asc())
        .limit(max(1, batch_limit))
    )
    result = await db.execute(stmt)
    chunks = result.scalars().all()

    updated = 0
    skipped = 0
    for chunk in chunks:
        text_content = (chunk.content or "").strip()
        if not text_content:
            skipped += 1
            continue
        embedding, model = await get_embedding_and_model(text_content)
        if embedding is None:
            skipped += 1
            continue
        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("chunk_embedding_dimension_mismatch", {
                "chunk_id": str(chunk.id), "model": model,
                "dimension": len(embedding), "expected": EXPECTED_EMBEDDING_DIM,
            })
            break
        chunk.embedding = embedding
        chunk.embedding_model = model
        updated += 1

    await db.flush()
    return {"checked": len(chunks), "updated": updated, "skipped": skipped, "model": current_model}


async def backfill_memory_source_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed memory_sources whose vector is missing or stale."""
    from sqlalchemy import text as sa_text

    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    result = await db.execute(
        sa_text("""
            SELECT id, context_text, quote
            FROM memory_sources
            WHERE capture_status = 'complete'
              AND (embedding IS NULL OR embedding_model IS NULL OR embedding_model != :current_model)
            ORDER BY created_at ASC
            LIMIT :batch_limit
        """),
        {"current_model": current_model, "batch_limit": max(1, batch_limit)},
    )
    rows = result.fetchall()

    updated = 0
    skipped = 0
    for row in rows:
        data = row._mapping
        embed_text = (data["context_text"] or data["quote"] or "").strip()
        if not embed_text:
            skipped += 1
            continue
        embedding, model = await get_embedding_and_model(embed_text)
        if embedding is None:
            skipped += 1
            continue
        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("source_embedding_dimension_mismatch", {
                "source_id": str(data["id"]), "model": model,
                "dimension": len(embedding), "expected": EXPECTED_EMBEDDING_DIM,
            })
            break
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        await db.execute(
            sa_text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
            {"vec": vec_str, "model": model, "sid": str(data["id"])},
        )
        updated += 1

    await db.flush()
    return {"checked": len(rows), "updated": updated, "skipped": skipped, "model": current_model}
