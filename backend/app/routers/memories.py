from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select
from pydantic import BaseModel, Field
from typing import Optional
import uuid
from app.utils.ids import parse_uuid

from app.database import get_db
from app.models.memory import Memory
from app.models.app_setting import AppSetting
from app.models.project import Project
from app.utils.embedding import get_embedding_and_model
from app.utils.llm import memory_completion
from app.utils.memory_errors import log_memory_error
from app.utils.memory_text import (
    is_valid_consolidated_memory_text,
    normalize_consolidated_memory_text,
)
from app.services.memory_archive import (
    MEMORY_LOCKED_ACTIVE_LIMITS,
    sync_memory_archive_state,
)
from app.services.memory_consolidation import (
    ConsolidatedMemoryDraft,
    parse_consolidation_drafts,
    run_memory_post_save_tasks,
)
from app.services.memory_gateway import (
    MemoryUpdateNotFound,
    inherit_memory_sources,
    update_existing_memory,
    write_explicit_memory,
)

router = APIRouter(prefix="/memories", tags=["memories"])

ALLOWED_MEMORY_SOURCES = {"chat", "consolidation", "manual", "diary", "reading", "writing", "moment"}


def normalize_memory_source(value: str | None) -> str:
    source = (value or "manual").strip().lower()
    if source not in ALLOWED_MEMORY_SOURCES:
        raise HTTPException(status_code=400, detail="Invalid memory source")
    return source


def memory_display_order_clauses():
    """SQL replica of the old Python memory_sort_key, so the list endpoint can
    sort and limit in the database while keeping the exact same ordering:
    locked first, then heat*0.75 + exp(-age_days/14)*0.25, then created_at."""
    active_at = func.coalesce(Memory.last_active, Memory.updated_at, Memory.created_at)
    age_days = func.extract("epoch", func.now() - active_at) / 86400.0
    heat = func.least(func.greatest(func.coalesce(Memory.heat, 0.0), 0.0), 1.0)
    display_score = heat * 0.75 + func.exp(0.0 - func.greatest(age_days, 0.0) / 14.0) * 0.25
    return (
        Memory.locked.desc(),
        display_score.desc(),
        Memory.created_at.desc(),
        Memory.id.desc(),
    )


async def ensure_memory_lock_limit(db: AsyncSession, memory_id: str) -> None:
    try:
        memory_uuid = uuid.UUID(memory_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid memory id")

    result = await db.execute(select(Memory).where(Memory.id == memory_uuid))
    memory = result.scalar_one_or_none()
    if not memory:
        raise HTTPException(status_code=404, detail="Memory not found")
    if memory.locked:
        return

    is_project = memory.project_id is not None
    cap = MEMORY_LOCKED_ACTIVE_LIMITS["project" if is_project else "daily"]
    stmt = select(func.count(Memory.id)).where(Memory.locked == True)
    if is_project:
        stmt = stmt.where(Memory.project_id == memory.project_id)
    else:
        stmt = stmt.where(Memory.project_id == None)
    count = int((await db.execute(stmt)).scalar() or 0)
    if count >= cap:
        raise HTTPException(status_code=409, detail="已到达上限")



def serialize_memory(mem: Memory, project_name: str | None = None) -> dict:
    project_id = str(mem.project_id) if mem.project_id else None
    return {
        "id": str(mem.id) if mem.id else None,
        "content": mem.content,
        "summary": mem.summary,
        "heat": mem.heat,
        "mood_score": mem.mood_score,
        "locked": mem.locked,
        "archived": bool(mem.archived),
        "archived_at": mem.archived_at.isoformat() if mem.archived_at else None,
        "archive_reason": mem.archive_reason,
        "source": mem.source or "chat",
        "source_id": mem.source_id,
        "valence": mem.valence,
        "arousal": mem.arousal,
        "activation_count": mem.activation_count or 0,
        "last_active": mem.last_active.isoformat() if mem.last_active else None,
        "category": mem.category,
        "tags": mem.tags or [],
        "project_id": project_id,
        "scope": "project" if project_id else "daily",
        "project_name": project_name,
        "project_missing": bool(project_id and not project_name),
        "source_conversation_id": str(mem.source_conversation_id) if mem.source_conversation_id else None,
        "created_at": mem.created_at.isoformat() if mem.created_at else None,
        "content_updated_at": mem.content_updated_at.isoformat() if mem.content_updated_at else None,
        "updated_at": mem.updated_at.isoformat() if mem.updated_at else None,
    }


class MemoryCreate(BaseModel):
    content: str
    mood_score: float = 0.5
    category: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    project_id: Optional[str] = None
    locked: bool = False
    source: str = "manual"
    source_id: Optional[str] = None
    valence: float = 0.5
    arousal: float = 0.3


class MemoryUpdate(BaseModel):
    content: Optional[str] = None
    locked: Optional[bool] = None
    category: Optional[str] = None
    tags: Optional[list[str]] = None
    heat: Optional[float] = None
    mood_score: Optional[float] = None
    summary: Optional[str] = None
    source: Optional[str] = None
    source_id: Optional[str] = None
    valence: Optional[float] = None
    arousal: Optional[float] = None
    activation_count: Optional[int] = None
    archived: Optional[bool] = None


class MemoryConsolidateRequest(BaseModel):
    project_id: Optional[str] = None
    limit: int = 14
    max_heat: float = 1.0
    delete_sources: bool = True


async def get_profile_user_display_name(db: AsyncSession) -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == "profile_user_name"))
    setting = result.scalar_one_or_none()
    return (setting.value if setting else "").strip()


async def summarize_memories(db: AsyncSession, memories: list[Memory]) -> list[ConsolidatedMemoryDraft]:
    user_display_name = await get_profile_user_display_name(db)
    if not user_display_name:
        raise HTTPException(status_code=400, detail="Profile username is required before consolidating memories")
    assistant_result = await db.execute(select(AppSetting).where(AppSetting.key == "profile_assistant_name"))
    assistant_setting = assistant_result.scalar_one_or_none()
    assistant_display_name = ((assistant_setting.value if assistant_setting else "") or "Sora").strip() or "Sora"
    identity_header = f"""[身份词表]
用户名称：{user_display_name}
助手名称：{assistant_display_name}
规则：
- 指代对方时必须使用“{user_display_name}”或更具体的对象名；不要用“用户”指代对方。
- 不要模仿用户设定里的回复风格；这里只做记忆整合，不要卖萌、不要用颜文字或emoji。
"""
    ordered_memories = sorted(
        memories,
        key=lambda mem: (mem.content_updated_at or mem.created_at or mem.updated_at),
        reverse=True,
    )
    required_source_indices = list(range(1, len(ordered_memories) + 1))
    memory_block = "\n".join(
        f"<memory_item index=\"{i}\" created_at=\"{(mem.created_at or mem.updated_at).isoformat() if (mem.created_at or mem.updated_at) else 'unknown'}\" "
        f"content_updated_at=\"{(mem.content_updated_at or mem.created_at or mem.updated_at).isoformat() if (mem.content_updated_at or mem.created_at or mem.updated_at) else 'unknown'}\" "
        f"updated_at=\"{(mem.updated_at or mem.created_at).isoformat() if (mem.updated_at or mem.created_at) else 'unknown'}\" "
        f"category=\"{mem.category or 'unknown'}\">\n{mem.content}\n</memory_item>"
        for i, mem in enumerate(ordered_memories, start=1)
    )

    is_project_scope = any(mem.project_id for mem in memories)
    scope_text = "项目" if is_project_scope else "日常"

    if is_project_scope:
        scope_rules = f"""
- 当前整合对象是项目记忆。只保留项目事实、规则、设定、进度、决定和持续约束。
- 按项目/作品/主题分组整合并输出：如果记忆涉及多个项目、作品或主题，必须分开整理，每个作品或主题至少 1 条，共输出 1 到 6 条；不要把不同故事的角色、设定、世界观、进度混在一起，也不要把多个作品压缩成一两条大杂烩。
- 每条记忆的主语和作品归属要明确，避免指代模糊。
- 新进展覆盖旧进展；未确认脑洞、试写、临时方案不能整合成既定规则。
- 如果某条原始记忆本身就是 {assistant_display_name} 的分析或解读（而非 {user_display_name} 确认的事实），整合时降权或删除，不要让它污染其他事实性记忆。
"""
        retry_scope_rules = f"""
当前是项目记忆。请按项目/作品/主题分开整理，只保留项目事实、设定、进度、canon 和约束；每条记忆的主语和作品归属要明确。最终仍必须输出 JSON，每条 memories[].content 内部写自然语言记忆正文。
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
当前是日常记忆。请默认写成互动式共同记忆：把 {user_display_name} 的长期信息、模式、偏好、计划或状态，和已有记忆中 {assistant_display_name} 当下已经表达过、确认过或稳定显露出的理解、态度和回应写在同一条里；无互动依据时才只保留 {user_display_name} 的事实，不要编造互动感或后续陪伴方案。最终仍必须输出 JSON，每条 memories[].content 内部写自然语言记忆正文。
"""

    mode_rules = """
- 当前是手动整合，可以保留较完整的长期背景和互动逻辑。请积极寻找合并点：主题相近、内容互补、或能归入同一条更高层概括的记忆都应该合并，而不是逐条粘贴或简单改写。
"""

    prompt = f"""你是一个记忆整理器。请把下面这些{scope_text}原始记忆提炼成 1 到 6 条更高层、更稳定、更有用的整合记忆。

核心要求：
- 合并重复信息，删除临时细节、流水账、低价值表述。
- 每条原始记忆的 <memory_item> 属性里有 created_at/content_updated_at/updated_at/category；这些元信息只用于判断时间和类别，绝对不要出现在输出结果里。
- 如果多条记忆描述同一事件、任务、决定、计划、设定、关系或长期模式的不同阶段，必须合并为时间最新的当前状态。
- 较新的“已完成、已放弃、已取消、已搁置、已改变方向、已决定、目前还剩、现在更倾向、之后改为”必须覆盖较旧的“打算、准备、可能、尚未完成、之前倾向”。
- 不要同时保留互相矛盾的新旧状态；只有转折本身有长期价值时，才简短写成“原本...后来...”。
- 对任务/项目/计划类记忆，优先写清当前状态：已完成什么、已放弃什么、还剩什么、下一步重点是什么。
- 必须覆盖每条源记忆中仍有长期价值的信息；不能为了压缩成更少条数而丢掉独立事实、稳定偏好、长期计划、关系理解、项目设定或当前状态。无法无损合并时，就拆成更多条输出。
{scope_rules}
{mode_rules}
- 每条 40 到 300 个中文字符，写清楚即可。
- 使用自然语言，不必以特定词开头；指代对方时必须使用“{user_display_name}”或更具体的对象名；不要用“用户”指代对方。
- 只输出一个 JSON 对象；不要输出 Markdown、编号、项目符号、标题、解释或额外说明。每条 memories[].content 内部必须是自然语言记忆正文。

{identity_header}

原始记忆：
{memory_block}

强制输出格式：只输出 JSON，不要 Markdown，不要解释。source_indices 使用上面 memory_item 的 index；每条整合记忆只能包含真正支撑它的源记忆，通常 2 到 3 条，必要时可以 1 到 4 条。本轮完整 index 集合是 {required_source_indices}；输出前逐项核对：每个 index 必须且只能出现一次，要么在某条 source_indices 中，要么在 discarded_source_indices 中；两者合并后的集合必须与本轮完整 index 集合完全相等。
{{"memories":[{{"content":"整合后的记忆正文","source_indices":[1,2]}}],"discarded_source_indices":[]}}
"""

    async def run_once(extra_instruction: str = "") -> list[ConsolidatedMemoryDraft]:
        raw = await memory_completion(db, [{"role": "user", "content": prompt + extra_instruction}], max_tokens=1100)
        return parse_consolidation_drafts(
            raw or "",
            user_display_name=user_display_name,
            assistant_display_name=assistant_display_name,
            source_count=len(ordered_memories),
            max_items=6,
        )

    try:
        try:
            drafts = await run_once()
        except ValueError as first_exc:
            print(
                f"[manual_memory_consolidation] retrying invalid first output "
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
                "\n\n上一次输出无效。请重新输出合法 JSON，不要输出 Markdown 或解释。每条 memories[] 必须包含 content 和 source_indices；不要在 content 里写元数据；指代对方时必须使用真实用户名或更具体的对象名，不要用“用户”指代对方。\n"
                + missing_indices_instruction
                + retry_scope_rules
            )

        if not drafts:
            raise ValueError("No valid consolidated memories returned")
        return drafts
    except Exception as e:
        print(f"Memory summarize error: {e}")
        raise


@router.get("/")
async def list_memories(
    project_id: Optional[str] = None,
    scope: str = "daily",
    limit: int = Query(100, ge=1, le=1000),
    archived: bool = False,
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(Memory, Project.name)
        .outerjoin(Project, Memory.project_id == Project.id)
        .where(Memory.archived == archived)
    )

    if project_id:
        try:
            project_uuid = uuid.UUID(project_id)
        except ValueError:
            return []
        stmt = stmt.where(Memory.project_id == project_uuid)
    elif scope == "all":
        pass
    elif scope == "project":
        stmt = stmt.where(Memory.project_id != None)
    else:
        stmt = stmt.where(Memory.project_id == None)

    stmt = stmt.order_by(*memory_display_order_clauses()).limit(max(1, limit))
    result = await db.execute(stmt)
    rows = result.all()
    return [serialize_memory(mem, project_name) for mem, project_name in rows]


@router.post("/")
async def create_memory(body: MemoryCreate, db: AsyncSession = Depends(get_db)):
    try:
        result = await write_explicit_memory(
            db=db,
            content=body.content,
            project_id=body.project_id,
            mood_score=body.mood_score,
            category=body.category,
            tags=body.tags,
            locked=body.locked,
            source=body.source,
            source_id=body.source_id,
            valence=body.valence,
            arousal=body.arousal,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    await db.commit()
    await db.refresh(result.memory)
    await run_memory_post_save_tasks(body.project_id)
    if await sync_memory_archive_state(db):
        await db.commit()
        await db.refresh(result.memory)
    return serialize_memory(result.memory, result.project_name)


@router.post("/consolidate")
async def consolidate_memories(body: MemoryConsolidateRequest, db: AsyncSession = Depends(get_db)):
    stmt = (
        select(Memory)
        .where(Memory.locked == False)
        .where(Memory.heat <= body.max_heat)
        .where((Memory.category != "consolidated") | (Memory.category == None))
        .where((Memory.source != "consolidation") | (Memory.source == None))
        .order_by(func.coalesce(Memory.content_updated_at, Memory.created_at, Memory.updated_at).desc(), Memory.created_at.desc())
        .limit(body.limit)
    )

    if body.project_id:
        project_uuid = parse_uuid(body.project_id, "project id")
        stmt = stmt.where(Memory.project_id == project_uuid)
    else:
        project_uuid = None
        stmt = stmt.where(Memory.project_id == None)

    result = await db.execute(stmt)
    source_memories = result.scalars().all()

    if len(source_memories) < 2:
        raise HTTPException(status_code=400, detail="Not enough memories to consolidate")

    try:
        drafts = await summarize_memories(db, source_memories)
    except Exception:
        await db.rollback()
        raise HTTPException(status_code=502, detail="Memory consolidation failed; source memories were kept")

    if not drafts:
        await db.rollback()
        raise HTTPException(status_code=502, detail="Memory consolidation returned no valid memories; source memories were kept")
    avg_heat = sum((m.heat or 1.0) for m in source_memories) / len(source_memories)
    avg_mood = sum((m.mood_score if m.mood_score is not None else 0.5) for m in source_memories) / len(source_memories)
    avg_activation = sum((m.activation_count or 0) for m in source_memories) / len(source_memories)
    mood_score = max(0.0, min(avg_mood, 1.0))

    ordered_sources = sorted(
        source_memories,
        key=lambda mem: (mem.content_updated_at or mem.created_at or mem.updated_at),
        reverse=True,
    )
    created_memories: list[str] = []

    for draft in drafts:
        summary_text = draft.content
        draft_source_memories = [
            ordered_sources[index - 1]
            for index in draft.source_indices
            if 1 <= index <= len(ordered_sources)
        ]
        if not draft_source_memories:
            await db.rollback()
            raise HTTPException(status_code=502, detail="Memory consolidation source mapping failed; source memories were kept")
        embedding, embedding_model = await get_embedding_and_model(summary_text)
        if embedding is None:
            await db.rollback()
            log_memory_error("manual_consolidation_embedding_failed", {"project_id": body.project_id})
            raise HTTPException(status_code=502, detail="Memory consolidation embedding failed; source memories were kept")
        new_memory = Memory(
            content=summary_text,
            summary=summary_text,
            heat=1.0,
            mood_score=mood_score,
            source="consolidation",
            source_id=str(draft_source_memories[0].source_conversation_id or "") if draft_source_memories else None,
            valence=mood_score,
            arousal=0.35,
            activation_count=0,
            category="consolidated",
            tags=["consolidated", "manual_consolidated", f"source_count:{len(draft_source_memories)}"],
            project_id=project_uuid,
            embedding=embedding,
            embedding_model=embedding_model,
        )
        db.add(new_memory)
        await db.flush()
        await inherit_memory_sources(
            db=db,
            new_memory=new_memory,
            source_memories=draft_source_memories,
            source_type="manual_consolidation",
        )
        created_memories.append(summary_text)

    if body.delete_sources:
        for mem in source_memories:
            await db.delete(mem)
    else:
        for mem in source_memories:
            mem.heat = max((mem.heat or 1.0) * 0.5, 0.05)

    await sync_memory_archive_state(db)
    await db.commit()
    return {
        "ok": True,
        "source_count": len(source_memories),
        "created_count": len(created_memories),
        "created_memories": created_memories,
        "deleted_sources": body.delete_sources,
    }


@router.patch("/{memory_id}")
async def update_memory(memory_id: str, body: MemoryUpdate, db: AsyncSession = Depends(get_db)):
    values = body.model_dump(exclude_unset=True)

    if values.get("locked") is True:
        await ensure_memory_lock_limit(db, memory_id)

    gateway_fields = {"content", "category", "tags"}
    gateway_kwargs = {key: values.pop(key) for key in list(values.keys()) if key in gateway_fields}

    try:
        result = await update_existing_memory(
            db=db,
            memory_id=memory_id,
            **gateway_kwargs,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except MemoryUpdateNotFound:
        raise HTTPException(status_code=404, detail="Memory not found")

    memory = result.memory

    effective_locked = values.get("locked", memory.locked)
    if values.get("archived") is True and effective_locked:
        raise HTTPException(status_code=409, detail="Locked memory cannot be archived")
    if values.get("locked") is True:
        memory.archived = False
        memory.archived_at = None
        memory.archive_reason = None

    if "summary" in values and values["summary"] is not None:
        memory.summary = str(values["summary"]).strip() or memory.content

    for key, value in values.items():
        if key == "summary":
            continue
        setattr(memory, key, value)

    await db.commit()
    await db.refresh(memory)
    if await sync_memory_archive_state(db):
        await db.commit()
        await db.refresh(memory)
    return serialize_memory(memory)


@router.delete("/{memory_id}")
async def delete_memory(memory_id: str, db: AsyncSession = Depends(get_db)):
    try:
        memory_uuid = uuid.UUID(memory_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid memory id")

    result = await db.execute(select(Memory).where(Memory.id == memory_uuid))
    memory = result.scalar_one_or_none()
    if not memory:
        raise HTTPException(status_code=404, detail="Memory not found")

    await db.delete(memory)
    await db.flush()
    # 删除可能腾出激活名额，让此前被自动归档的记忆解除归档。
    await sync_memory_archive_state(db)
    await db.commit()
    return {"ok": True}
