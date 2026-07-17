import math
import json
import uuid
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from itertools import combinations

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal
from app.models.app_setting import AppSetting
from app.models.memory import Memory
from app.utils.embedding import get_embedding_and_model
from app.utils.llm import memory_completion
from app.utils.memory_errors import log_memory_error
from app.services.memory_archive import sync_memory_archive_state, evict_excess_consolidated_memories
from app.services.memory_gateway import inherit_memory_sources
from app.utils.memory_text import (
    is_valid_consolidated_memory_text,
    normalize_consolidated_memory_text,
)

MEMORY_AUTO_CONSOLIDATE_THRESHOLD = 15
MEMORY_AUTO_CONSOLIDATE_BATCH = 10
MEMORY_CONSOLIDATION_RETRY_DELAYS = [
    timedelta(minutes=10),
    timedelta(minutes=30),
    timedelta(hours=2),
    timedelta(hours=6),
    timedelta(hours=24),
]


@dataclass
class ConsolidatedMemoryDraft:
    content: str
    source_indices: list[int]


def _extract_json_payload(raw: str) -> dict | None:
    text = (raw or "").strip()
    if not text:
        return None
    text = text.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        payload = json.loads(text[start:end + 1])
    except Exception:
        return None
    return payload if isinstance(payload, dict) else None


def parse_consolidation_drafts(
    raw: str,
    *,
    user_display_name: str,
    assistant_display_name: str,
    source_count: int,
    max_items: int,
) -> list[ConsolidatedMemoryDraft]:
    payload = _extract_json_payload(raw)
    if not payload:
        raise ValueError("invalid_consolidation_json")

    raw_items = payload.get("memories")
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("missing_consolidated_memories")
    if len(raw_items) > max_items:
        raise ValueError("too_many_consolidated_memories")

    drafts: list[ConsolidatedMemoryDraft] = []
    used_indices: set[int] = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, dict):
            continue
        content = normalize_consolidated_memory_text(
            str(raw_item.get("content") or ""),
            user_display_name,
            assistant_display_name,
        )
        if not is_valid_consolidated_memory_text(content, user_display_name):
            continue
        raw_indices = raw_item.get("source_indices")
        if not isinstance(raw_indices, list):
            continue
        source_indices: list[int] = []
        for value in raw_indices:
            if isinstance(value, int) and 1 <= value <= source_count and value not in source_indices:
                source_indices.append(value)
        if not source_indices:
            continue
        used_indices.update(source_indices)
        drafts.append(ConsolidatedMemoryDraft(content=content, source_indices=source_indices))

    if not drafts:
        raise ValueError("no_valid_consolidated_memories")

    discarded_indices: set[int] = set()
    raw_discarded = payload.get("discarded_source_indices") or []
    if isinstance(raw_discarded, list):
        discarded_indices = {
            value for value in raw_discarded
            if isinstance(value, int) and 1 <= value <= source_count
        }

    all_indices = set(range(1, source_count + 1))
    missing = all_indices - used_indices - discarded_indices
    if missing:
        raise ValueError(f"missing_source_indices:{sorted(missing)}")

    return drafts


async def get_app_settings(db: AsyncSession, keys: list[str]) -> dict[str, str]:
    result = await db.execute(select(AppSetting).where(AppSetting.key.in_(keys)))
    rows = result.scalars().all()
    return {row.key: row.value for row in rows}


async def get_required_profile_user_display_name(db: AsyncSession) -> str:
    saved_settings = await get_app_settings(db, ["profile_user_name"])
    return (saved_settings.get("profile_user_name") or "").strip()


def memory_freshness(memory: Memory):
    return memory.content_updated_at or memory.created_at or memory.updated_at or datetime.min.replace(tzinfo=timezone.utc)


def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a <= 0 or norm_b <= 0:
        return 0.0
    return dot / (norm_a * norm_b)


def build_memory_similarity_matrix(vectors: list[list[float]]) -> list[list[float]]:
    size = len(vectors)
    similarities = [[0.0 for _ in range(size)] for _ in range(size)]
    for i in range(size):
        similarities[i][i] = 1.0
        for j in range(i + 1, size):
            similarity = cosine_similarity(vectors[i], vectors[j])
            similarities[i][j] = similarity
            similarities[j][i] = similarity
    return similarities


def score_memory_selection_combo(combo: tuple[int, ...], similarities: list[list[float]]) -> float:
    score = 0.0
    isolated_count = 0
    weak_neighbor_count = 0

    for index in combo:
        neighbor_scores = sorted(
            (similarities[index][other] for other in combo if other != index),
            reverse=True,
        )
        top1 = neighbor_scores[0] if len(neighbor_scores) >= 1 else 0.0
        top2 = neighbor_scores[1] if len(neighbor_scores) >= 2 else 0.0

        score += top1 * 0.7 + top2 * 0.3
        if top1 < 0.58:
            score -= 0.35
            isolated_count += 1
        elif top1 < 0.65:
            score -= 0.08
            weak_neighbor_count += 1
        if top2 >= 0.60:
            score += 0.03

    # Tiny tie-break: keep the older end of the 15-candidate window when semantic density ties.
    score += sum((len(similarities) - index) * 0.0001 for index in combo)
    score -= isolated_count * 0.05 + weak_neighbor_count * 0.01
    return score / max(len(combo), 1)


def _consolidation_scope_key(project_id: str | None) -> str:
    return f"project:{project_id}" if project_id else "daily"


async def _clear_consolidation_retry(db: AsyncSession, project_id: str | None) -> None:
    await db.execute(
        text("DELETE FROM memory_consolidation_retries WHERE scope_key = :scope_key"),
        {"scope_key": _consolidation_scope_key(project_id)},
    )


async def _record_consolidation_retry(project_id: str | None, error: Exception) -> dict:
    scope_key = _consolidation_scope_key(project_id)
    async with AsyncSessionLocal() as db:
        current = (
            await db.execute(
                text("""
                    SELECT attempts
                    FROM memory_consolidation_retries
                    WHERE scope_key = :scope_key
                    FOR UPDATE
                """),
                {"scope_key": scope_key},
            )
        ).mappings().one_or_none()
        attempts = int(current["attempts"] if current else 0) + 1
        exhausted = attempts > len(MEMORY_CONSOLIDATION_RETRY_DELAYS)
        delay = MEMORY_CONSOLIDATION_RETRY_DELAYS[min(attempts - 1, len(MEMORY_CONSOLIDATION_RETRY_DELAYS) - 1)]
        next_retry_at = None if exhausted else datetime.now(timezone.utc) + delay
        await db.execute(
            text("""
                INSERT INTO memory_consolidation_retries (
                    scope_key, project_id, attempts, status, next_retry_at,
                    last_error, created_at, updated_at
                )
                VALUES (
                    :scope_key, CAST(:project_id AS uuid), :attempts, :status,
                    :next_retry_at, :last_error, now(), now()
                )
                ON CONFLICT (scope_key) DO UPDATE SET
                    project_id = EXCLUDED.project_id,
                    attempts = EXCLUDED.attempts,
                    status = EXCLUDED.status,
                    next_retry_at = EXCLUDED.next_retry_at,
                    last_error = EXCLUDED.last_error,
                    updated_at = now()
            """),
            {
                "scope_key": scope_key,
                "project_id": project_id,
                "attempts": attempts,
                "status": "exhausted" if exhausted else "pending",
                "next_retry_at": next_retry_at,
                "last_error": repr(error)[:2000],
            },
        )
        await db.commit()
        return {
            "scope_key": scope_key,
            "attempts": attempts,
            "status": "exhausted" if exhausted else "pending",
            "next_retry_at": next_retry_at.isoformat() if next_retry_at else None,
        }


async def run_memory_post_save_tasks(project_id: str | None) -> dict:
    async with AsyncSessionLocal() as db:
        try:
            scope_key = _consolidation_scope_key(project_id)
            lock_acquired = await db.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtext(:scope_key))"),
                {"scope_key": scope_key},
            )
            if not lock_acquired:
                await db.rollback()
                return {
                    "ok": True,
                    "project_id": project_id,
                    "consolidated": False,
                    "skipped": "scope_busy",
                }
            consolidated = await auto_consolidate_memories_if_needed(db, project_id)
            await sync_memory_archive_state(db)
            eviction = await evict_excess_consolidated_memories(db)
            if eviction.get('deleted'):
                print(f'[memory_consolidation] post-save eviction: {eviction}')
            await _clear_consolidation_retry(db, project_id)
            await db.commit()
            return {
                "ok": True,
                "project_id": project_id,
                "consolidated": bool(consolidated),
            }
        except Exception as exc:
            await db.rollback()
            print(f"[run_memory_post_save_tasks] failed; saved memory is kept error={repr(exc)}")
            log_memory_error("auto_consolidation_failed", {"project_id": project_id, "error": repr(exc)})
            retry = await _record_consolidation_retry(project_id, exc)
            return {
                "ok": False,
                "project_id": project_id,
                "error": repr(exc),
                "retry": retry,
            }


async def run_due_memory_consolidation_retries(limit: int = 3) -> dict:
    async with AsyncSessionLocal() as db:
        due = (
            await db.execute(
                text("""
                    SELECT scope_key, project_id::text AS project_id
                    FROM memory_consolidation_retries
                    WHERE status = 'pending'
                      AND next_retry_at <= now()
                    ORDER BY next_retry_at ASC
                    LIMIT :limit
                """),
                {"limit": max(1, min(int(limit or 3), 10))},
            )
        ).mappings().all()

    results = []
    for item in due:
        results.append(await run_memory_post_save_tasks(item["project_id"]))
    return {"due": len(due), "results": results}


async def auto_consolidate_memories_if_needed(db: AsyncSession, project_id: str | None):
    project_uuid = uuid.UUID(str(project_id)) if project_id else None

    freshness = func.coalesce(Memory.content_updated_at, Memory.created_at, Memory.updated_at)
    stmt = (
        select(Memory)
        .where(Memory.locked == False)
        .where((Memory.category != "consolidated") | (Memory.category == None))
        .where((Memory.source != "consolidation") | (Memory.source == None))
        .order_by(freshness.asc(), Memory.created_at.asc())
    )
    if project_uuid:
        stmt = stmt.where(Memory.project_id == project_uuid)
    else:
        stmt = stmt.where(Memory.project_id == None)

    result = await db.execute(stmt)
    memories = result.scalars().all()

    if len(memories) < MEMORY_AUTO_CONSOLIDATE_THRESHOLD:
        return False

    candidate_memories = memories[:MEMORY_AUTO_CONSOLIDATE_THRESHOLD]
    try:
        source_memories = await select_memories_for_auto_consolidation(candidate_memories)
        drafts = await summarize_memories_for_auto_consolidation(db, source_memories)
    except Exception as exc:
        print(f"[auto_consolidate_memories_if_needed] consolidation failed; keeping source memories error={repr(exc)}")
        raise

    if not source_memories or not drafts:
        print("[auto_consolidate_memories_if_needed] no summaries returned; keeping source memories")
        raise ValueError("auto consolidation returned no usable summaries")

    avg_heat = sum((m.heat or 1.0) for m in source_memories) / len(source_memories)
    avg_mood = sum((m.mood_score if m.mood_score is not None else 0.5) for m in source_memories) / len(source_memories)
    ordered_sources = sorted(source_memories, key=memory_freshness)

    for draft in drafts:
        summary_text = draft.content
        draft_source_memories = [
            ordered_sources[index - 1]
            for index in draft.source_indices
            if 1 <= index <= len(ordered_sources)
        ]
        if not draft_source_memories:
            raise ValueError("consolidated memory missing source memories")
        embedding, embedding_model = await get_embedding_and_model(summary_text)
        if embedding is None:
            raise ValueError("Failed to get embedding for consolidated memory, aborting")
        new_memory = Memory(
            content=summary_text,
            summary=summary_text,
            heat=min(avg_heat + 0.1, 1.0),
            mood_score=max(0.0, min(avg_mood, 1.0)),
            source="consolidation",
            source_id=str(draft_source_memories[0].source_conversation_id or "") if draft_source_memories else None,
            valence=max(0.0, min(avg_mood, 1.0)),
            arousal=0.35,
            activation_count=0,
            category="consolidated",
            tags=["consolidated", "auto_consolidated", f"source_count:{len(draft_source_memories)}"],
            project_id=project_uuid,
            source_conversation_id=draft_source_memories[0].source_conversation_id if draft_source_memories else None,
            embedding=embedding,
            embedding_model=embedding_model,
        )
        db.add(new_memory)
        await db.flush()
        await inherit_memory_sources(
            db=db,
            new_memory=new_memory,
            source_memories=draft_source_memories,
            source_type="auto_consolidation",
        )

    for memory in source_memories:
        await db.delete(memory)
    return True


async def select_memories_for_auto_consolidation(memories: list[Memory]) -> list[Memory]:
    if len(memories) <= MEMORY_AUTO_CONSOLIDATE_BATCH:
        return memories[:MEMORY_AUTO_CONSOLIDATE_BATCH]

    fallback = memories[:MEMORY_AUTO_CONSOLIDATE_BATCH]

    try:
        vectors: list[list[float]] = []
        for memory in memories:
            embedding = memory.embedding
            if embedding is None:
                embedding, embedding_model = await get_embedding_and_model(memory.content)
                if embedding is not None:
                    memory.embedding = embedding
                    memory.embedding_model = embedding_model
            if embedding is None:
                raise ValueError(f"missing embedding for memory {memory.id}")
            vectors.append([float(value) for value in embedding])

        similarities = build_memory_similarity_matrix(vectors)
        best_combo: tuple[int, ...] | None = None
        best_score = float("-inf")

        for combo in combinations(range(len(memories)), MEMORY_AUTO_CONSOLIDATE_BATCH):
            score = score_memory_selection_combo(combo, similarities)
            if score > best_score:
                best_score = score
                best_combo = combo

        if best_combo is None:
            return []

        selected = [memories[index] for index in best_combo]
        print(
            "[auto_memory_consolidation] vector_selected "
            f"indices={[index + 1 for index in best_combo]} score={best_score:.4f}"
        )
        return selected
    except Exception as exc:
        print(f"[auto_memory_consolidation] vector selection failed, skipping this round: {exc}")
        return []


async def summarize_memories_for_auto_consolidation(db: AsyncSession, memories: list[Memory]) -> list[ConsolidatedMemoryDraft]:
    if not memories:
        return []

    user_display_name = await get_required_profile_user_display_name(db)
    if not user_display_name:
        return []

    saved_names = await get_app_settings(db, ["profile_assistant_name"])
    assistant_display_name = (saved_names.get("profile_assistant_name") or "Sora").strip() or "Sora"
    identity_header = f"""[身份词表]
用户名称：{user_display_name}
助手名称：{assistant_display_name}
规则：
- 指代对方时必须使用“{user_display_name}”或更具体的对象名；不要用“用户”指代对方。
- 不要模仿用户设定里的回复风格；这里只做记忆整合，不要卖萌、不要用颜文字或emoji。
"""

    ordered_memories = sorted(memories, key=memory_freshness)
    required_source_indices = list(range(1, len(ordered_memories) + 1))
    memory_block = "\n".join([
        f"<memory_item index=\"{i + 1}\" created_at=\"{(m.created_at or m.updated_at).isoformat() if (m.created_at or m.updated_at) else 'unknown'}\" "
        f"content_updated_at=\"{(m.content_updated_at or m.created_at or m.updated_at).isoformat() if (m.content_updated_at or m.created_at or m.updated_at) else 'unknown'}\" "
        f"updated_at=\"{(m.updated_at or m.created_at).isoformat() if (m.updated_at or m.created_at) else 'unknown'}\" "
        f"category=\"{m.category or 'unknown'}\">\n{m.content}\n</memory_item>"
        for i, m in enumerate(ordered_memories)
    ])

    is_project_scope = any(memory.project_id for memory in memories)
    scope_text = "项目" if is_project_scope else "日常"

    if is_project_scope:
        scope_rules = f"""
- 当前整合对象是项目记忆。请按项目事实、规则、设定、进度、决定、持续约束和创作/工作连续性来整理。
- 按项目/作品/主题分组整合：如果候选涉及多个项目、作品或主题，必须分开整理，不要把不同作品/主题的角色、设定、进度揉成一条。
- 每条记忆的主语和作品归属要明确，避免指代模糊。
- 如果某条原始记忆本身就是 {assistant_display_name} 的分析或解读（而非 {user_display_name} 确认的事实），整合时降权或删除，不要让它污染其他事实性记忆。
- 对项目进展、阶段方向、设定/canon、人物关系、世界观规则、时间线、文风等内容，新进展必须覆盖旧进展；未确认脑洞、试写、临时方案不能整合成既定规则。
"""
        retry_scope_rules = f"""
当前是项目记忆。请按项目/作品/主题分开整理，只保留项目事实、设定、进度、canon 和约束；每条记忆的主语和作品归属要明确。
"""
    else:
        scope_rules = f"""
- 当前整合对象是日常记忆。日常整合记忆默认应写成互动式共同记忆，而不是用户资料卡。
- 日常整合记忆里不要出现“助手”或“助理”字样；需要指代时一律用“{assistant_display_name}”。
- 每条日常整合记忆优先整理两部分：先写 {user_display_name} 的长期信息、模式、偏好、计划或状态，再写已有记忆中 {assistant_display_name} 当下已经表达过、确认过或稳定显露出的理解、态度和回应。
- 如果原始记忆没有足够互动依据，才只保留 {user_display_name} 的事实；不要为了互动感编造 {assistant_display_name} 没有依据的感受、承诺或后续陪伴方案。
- 不要把 {assistant_display_name} 的观察、感受或回应误写成 {user_display_name} 的事实；也不要把 {user_display_name} 的事实误写成 {assistant_display_name} 的感受。
- 保留已有互动中反复出现且有长期意义的理解、态度和回应方式，例如安全感、协作边界、回滚点或已经形成的陪伴方式；删除临时比喻、卖萌、客套、即时情绪和重复修辞。
- 对计划、状态、偏好、关系和长期模式，新进展必须覆盖旧进展；只有转折本身有长期价值时，才简短保留变化过程。
- 不要写成“{assistant_display_name} 以后应该...”的操作手册；要写成这段关系/互动已经留下的稳定理解。
"""
        retry_scope_rules = f"""
当前是日常记忆。请默认写成互动式共同记忆：把 {user_display_name} 的长期信息、模式、偏好、计划或状态，和已有记忆中 {assistant_display_name} 当下已经表达过、确认过或稳定显露出的理解、态度和回应写在同一条里；无互动依据时才只保留 {user_display_name} 的事实，不要编造互动感或后续陪伴方案。
"""

    mode_rules = """
- 当前是自动整合。这些记忆已经过语义相关性筛选，彼此之间大概率存在可合并的信息。请积极寻找合并点：主题相近、内容互补、或能归入同一条更高层概括的记忆都应该合并，而不是逐条保留原文。合并时用更高层的概括替代重复细节，但不要扩写原文没有支撑的新含义。
"""

    prompt = f"""请把下面这些{scope_text}记忆整合成 1 到 4 条更高层、更稳定、更简洁的整合记忆。

要求：
1. 合并重复信息，删除临时细节、流水账、低价值表述。
2. 每条记忆的 <memory_item> 属性里有 created_at/content_updated_at/updated_at/category；这些元信息只用于判断时间和类别，绝对不要出现在输出结果里。
3. 如果多条记忆描述同一事件、任务、决定、计划、设定、关系或长期模式的不同阶段，必须合并为时间最新的当前状态。
4. 较新的“已完成、已放弃、已取消、已搁置、已改变方向、已决定、目前还剩、现在更倾向、之后改为”必须覆盖较旧的“打算、准备、可能、尚未完成、之前倾向”。
5. 不要同时保留互相矛盾的新旧状态；只有转折本身有长期价值时，才简短写成“原本...后来...”。
6. 对任务/项目/计划类记忆，优先写清当前状态：已完成什么、已放弃什么、还剩什么、下一步重点是什么。
7. 必须覆盖每条源记忆中仍有长期价值的信息；不能为了压缩成更少条数而丢掉独立事实、稳定偏好、长期计划、关系理解、项目设定或当前状态。无法无损合并时，就拆成更多条输出。
{scope_rules}
{mode_rules}
8. 每条 40 到 300 个中文字符，写清楚即可。
9. 使用自然语言，不必以特定词开头；指代对方时必须使用“{user_display_name}”或更具体的对象名；不要用“用户”指代对方。
10. 只输出一个 JSON 对象；不要输出 Markdown、编号、项目符号、标题、解释或额外说明。每条 memories[].content 内部必须是自然语言记忆正文。
11. created_at、content_updated_at、updated_at、category 只用于判断时间和类别，绝对不要出现在输出结果里。

{identity_header}

记忆列表：
{memory_block}

强制输出格式：只输出 JSON，不要 Markdown，不要解释。source_indices 使用上面 memory_item 的 index；每条整合记忆只能包含真正支撑它的源记忆，通常 2 到 3 条，必要时可以 1 到 4 条。本轮完整 index 集合是 {required_source_indices}；输出前逐项核对：每个 index 必须且只能出现一次，要么在某条 source_indices 中，要么在 discarded_source_indices 中；两者合并后的集合必须与本轮完整 index 集合完全相等。
{{"memories":[{{"content":"整合后的记忆正文","source_indices":[1,2]}}],"discarded_source_indices":[]}}
"""

    async def run_once(extra_instruction: str = "") -> list[ConsolidatedMemoryDraft]:
        raw = await memory_completion(db, [{"role": "user", "content": prompt + extra_instruction}], max_tokens=1400)
        return parse_consolidation_drafts(
            raw or "",
            user_display_name=user_display_name,
            assistant_display_name=assistant_display_name,
            source_count=len(ordered_memories),
            max_items=4,
        )

    try:
        try:
            drafts = await run_once()
        except ValueError as first_exc:
            print(
                f"[auto_memory_consolidation] retrying invalid first output "
                f"scope={scope_text} source_count={len(memories)} error={first_exc}"
            )
            retry_error = str(first_exc)
            missing_indices_instruction = ""
            if retry_error.startswith("missing_source_indices:"):
                missing_indices_instruction = (
                    f"\n上一次输出遗漏了这些源记忆编号："
                    f"{retry_error.removeprefix('missing_source_indices:')}。"
                    "本次必须逐项核对，确保从 1 到全部输入数量的每个 index，"
                    "都且只出现在某条 source_indices 或 discarded_source_indices 中。"
                )
            drafts = await run_once(
                "\n\n上一次输出无效。请重新输出合法 JSON，不要输出 Markdown 或解释。每条 memories[] 必须包含 content 和 source_indices；不要在 content 里写 created_at、content_updated_at、updated_at、category、id、mood_score 等元数据；指代对方时必须使用真实用户名或更具体的对象名，不要用“用户”指代对方。\n"
                + missing_indices_instruction
                + retry_scope_rules
            )

        if not drafts:
            raise ValueError("no valid auto consolidation output")
        return drafts
    except Exception as exc:
        print(f"Auto memory consolidation error: {exc}")
        raise
