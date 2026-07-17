from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text

from app.models.memory import Memory
from app.models.app_setting import AppSetting
from app.utils.embedding import get_embedding_and_model


DAILY_PROJECT_MEMORY_DISTANCE_PENALTY = 0.06
PROJECT_MEMORY_CUE_PENALTY = 0.0

MEMORY_QUERY_CUES = (
    "之前", "以前", "上次", "记得", "还记得", "你知道",
    "偏好", "习惯", "项目", "日记", "记忆", "资料", "设定", "名字", "称呼",
)

PROJECT_MEMORY_CUES = (
    "设定", "角色", "人设", "世界观", "剧情", "oc", "OC", "canon", "Canon",
)

DEFAULT_MEMORY_LIMIT = 4
EXPLICIT_MEMORY_LIMIT = 5
DEFAULT_MAX_DISTANCE = 0.50
EXPLICIT_MAX_DISTANCE = 0.58


def query_likely_needs_memory(query: str) -> bool:
    q = (query or "").strip()
    if not q:
        return False
    return any(cue in q for cue in MEMORY_QUERY_CUES)


def query_likely_needs_project_memory(query: str) -> bool:
    q = (query or "").strip()
    if not q:
        return False
    return any(cue in q for cue in PROJECT_MEMORY_CUES)


def _float(value, default: float) -> float:
    try:
        return float(value if value is not None else default)
    except Exception:
        return default


def _is_consolidated(mem: Memory) -> bool:
    tags = set(mem.tags or [])
    return (
        mem.category == "consolidated"
        or (mem.source or "") == "consolidation"
        or "consolidated" in tags
        or "auto_consolidated" in tags
        or "manual_consolidated" in tags
    )


def _emotion_query(query: str) -> bool:
    q = query or ""
    return any(cue in q for cue in ("心情", "情绪", "难过", "开心", "焦虑", "压力", "害怕", "喜欢", "讨厌", "关系", "状态"))


def _recall_score(mem: Memory, distance: float, emotion_query: bool) -> float:
    semantic = max(0.0, 1.0 - min(max(distance, 0.0), 1.0))
    heat = max(0.0, min(_float(mem.heat, 0.0), 1.0))
    mood_score = max(0.0, min(_float(mem.mood_score, 0.5), 1.0))
    arousal = max(0.0, min(_float(mem.arousal, 0.3), 1.0))

    score = semantic * 0.92 + heat * 0.04

    if emotion_query:
        emotion_strength = abs(mood_score - 0.5) + arousal * 0.5
        score += emotion_strength * 0.04

    if mem.locked:
        score += 0.02

    return score


async def _load_memories_by_ids(db: AsyncSession, ids) -> dict:
    ids = list(ids)
    if not ids:
        return {}
    result = await db.execute(select(Memory).where(Memory.id.in_(ids)))
    return {mem.id: mem for mem in result.scalars().all()}


async def _touch_injected_memories(db: AsyncSession, memories: list[Memory]) -> None:
    if not memories:
        return
    now = datetime.now(timezone.utc)
    for mem in memories:
        heat = max(0.0, min(_float(mem.heat, 0.0), 1.0))
        half_life_days = 42 if _is_consolidated(mem) else 14
        recovery_days = 1.0 + (1.0 - heat) * 2.0
        hit_recovery = 1.0 - (0.5 ** (recovery_days / half_life_days))

        # Intentional search hits recover roughly one day for hot memories,
        # up to about three days for cold memories.
        mem.heat = min(1.0, heat + (1.0 - heat) * hit_recovery)
        mem.last_active = now
        mem.activation_count = int(mem.activation_count or 0) + 1
    await db.flush()


async def _touch_passively_injected_memories(db: AsyncSession, memories: list[Memory]) -> None:
    if not memories:
        return
    now = datetime.now(timezone.utc)
    for mem in memories:
        heat = max(0.0, min(_float(mem.heat, 0.0), 1.0))
        half_life_days = 42 if _is_consolidated(mem) else 14
        recovery_days = 0.25
        hit_recovery = 1.0 - (0.5 ** (recovery_days / half_life_days))

        # Passive prompt injection is only a weak background touch:
        # four injected recalls roughly offset one day of decay.
        last_active = mem.last_active or mem.created_at or now
        if last_active.tzinfo is None:
            last_active = last_active.replace(tzinfo=timezone.utc)
        else:
            last_active = last_active.astimezone(timezone.utc)

        mem.heat = min(1.0, heat + (1.0 - heat) * hit_recovery)
        mem.last_active = min(now, last_active + timedelta(hours=6))
        mem.activation_count = int(mem.activation_count or 0) + 1
    await db.flush()


async def get_relevant_memories(
    db: AsyncSession,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
) -> list[Memory]:
    needs_memory = query_likely_needs_memory(query)
    needs_project_memory = query_likely_needs_project_memory(query)
    project_penalty = PROJECT_MEMORY_CUE_PENALTY if needs_project_memory else DAILY_PROJECT_MEMORY_DISTANCE_PENALTY

    result = await db.execute(
        select(AppSetting.value).where(AppSetting.key == 'passive_memory_inject_limit')
    )
    row = result.scalar_one_or_none()
    configured_limit = DEFAULT_MEMORY_LIMIT
    if row:
        try:
            configured_limit = max(1, min(int(row), 10))
        except (ValueError, TypeError):
            pass
    effective_limit = (configured_limit + 1) if needs_memory else configured_limit
    max_distance = EXPLICIT_MAX_DISTANCE if needs_memory else DEFAULT_MAX_DISTANCE

    embedding, embedding_model = await get_embedding_and_model(query)

    if embedding is None:
        if not needs_memory:
            return []
        stmt = (
            select(Memory)
            .order_by(Memory.heat.desc(), Memory.created_at.desc())
            .limit(min(effective_limit, 3))
        )
        if project_id:
            stmt = stmt.where(Memory.project_id == project_id)
        result = await db.execute(stmt)
        memories = result.scalars().all()
        # 本函数只负责检索，不改热度。注意：调用方（被动注入）可能随后调用
        # _touch_passively_injected_memories 做弱触碰；search_memory 工具则做完整触碰。
        return memories

    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    candidate_limit = max(effective_limit * 5, 20)

    if project_id:
        sql = text("""
            SELECT
              id,
              embedding <=> CAST(:vec AS vector) AS distance
            FROM memories
            WHERE project_id = :pid
              AND embedding IS NOT NULL
              AND embedding_model = :embedding_model
              AND (embedding <=> CAST(:vec AS vector)) <= :max_distance
            ORDER BY embedding <=> CAST(:vec AS vector)
            LIMIT :candidate_limit
        """)
        params = {
            "pid": project_id,
            "vec": vec_str,
            "embedding_model": embedding_model,
            "max_distance": max_distance,
            "candidate_limit": candidate_limit,
        }
    else:
        sql = text("""
            SELECT
              id,
              (
                (embedding <=> CAST(:vec AS vector))
                + CASE WHEN project_id IS NULL THEN 0.0 ELSE :project_penalty END
              ) AS distance
            FROM memories
            WHERE embedding IS NOT NULL
              AND embedding_model = :embedding_model
              AND (embedding <=> CAST(:vec AS vector)) <= :max_distance
            ORDER BY
              (
                (embedding <=> CAST(:vec AS vector))
                + CASE WHEN project_id IS NULL THEN 0.0 ELSE :project_penalty END
              )
            LIMIT :candidate_limit
        """)
        params = {
            "vec": vec_str,
            "embedding_model": embedding_model,
            "project_penalty": project_penalty,
            "max_distance": max_distance,
            "candidate_limit": candidate_limit,
        }

    result = await db.execute(sql, params)
    rows = result.fetchall()
    if not rows:
        return []

    distances = {row._mapping["id"]: float(row._mapping["distance"]) for row in rows}
    loaded = await _load_memories_by_ids(db, distances.keys())
    emotion_query = _emotion_query(query)

    scored = []
    for mem_id, distance in distances.items():
        mem = loaded.get(mem_id)
        if not mem:
            continue
        scored.append((mem, _recall_score(mem, distance, emotion_query)))
    # 按综合召回分排序后再截断，否则热度/情绪/锁定加成不会生效
    scored.sort(key=lambda item: item[1], reverse=True)
    memories = [mem for mem, _ in scored[:effective_limit]]
    # 本函数只负责检索，不改热度。注意：调用方（被动注入）可能随后调用
    # _touch_passively_injected_memories 做弱触碰；search_memory 工具则做完整触碰。
    return memories


def format_memories_for_prompt(memories: list[Memory]) -> str:
    if not memories:
        return ""
    lines = [
        "<memory_candidates>",
        "For reference only. Use only when directly relevant; ignore unrelated items. Each item includes memory_id. If exact wording, source context, or details are needed, call recall_memory_source(memory_id=...).",
    ]
    for m in memories:
        ts = m.created_at.strftime("%Y-%m-%d") if m.created_at else ""
        scope = "project" if m.project_id else "daily"
        state = "locked" if m.locked else ("consolidated" if _is_consolidated(m) else "active")
        memory_id = str(m.id) if m.id else ""
        lines.append(f"- memory_id={memory_id} ({ts}; {scope}; {state}) {m.content}")
    lines.append("</memory_candidates>")
    return "\n".join(lines)
