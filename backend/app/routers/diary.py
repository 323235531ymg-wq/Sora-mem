from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text, delete
from pydantic import BaseModel
from typing import Optional
from datetime import datetime, timedelta, timezone
import uuid
from app.utils.ids import parse_uuid
import json
import hashlib
import asyncio
from datetime import datetime as _datetime_for_tasks
import httpx

from app.database import get_db, AsyncSessionLocal
from app.models.diary import Diary, DiaryGenerationTask
from app.models.conversation import Conversation, Message
from app.models.memory import Memory
from app.models.moment import Moment
from app.models.project import Project
from app.models.app_setting import AppSetting
from app.utils.embedding import get_embedding, get_embedding_and_model
from app.services.memory_gateway import escape_like
from app.config import settings
from app.utils.llm import memory_completion

router = APIRouter(prefix="/diary", tags=["diary"])

DIARY_GENERATION_TASK_TTL_SECONDS = 30 * 60
DIARY_BACKGROUND_TASKS: set[asyncio.Task] = set()


class DiaryGenerationTaskRequest(BaseModel):
    entry_type: str = "daily"
    offset: int = 0
    client_key: Optional[str] = None


def _task_now_iso() -> str:
    return _datetime_for_tasks.now(timezone.utc).isoformat()


def _serialize_generation_task(task: DiaryGenerationTask) -> dict:
    return {
        "task_id": str(task.id),
        "status": task.status,
        "entry_type": task.entry_type,
        "offset": task.offset,
        "client_key": task.client_key,
        "entry": task.entry,
        "error": task.error,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "updated_at": task.updated_at.isoformat() if task.updated_at else None,
    }


async def _cleanup_diary_generation_tasks(db: AsyncSession) -> None:
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=DIARY_GENERATION_TASK_TTL_SECONDS)
    await db.execute(
        delete(DiaryGenerationTask).where(
            DiaryGenerationTask.status.in_(["done", "error"]),
            DiaryGenerationTask.finished_at.isnot(None),
            DiaryGenerationTask.finished_at < cutoff,
        )
    )
    await db.commit()


def _start_diary_background_task(task_id: str) -> None:
    task = asyncio.create_task(_run_diary_generation_task(task_id))
    DIARY_BACKGROUND_TASKS.add(task)
    task.add_done_callback(DIARY_BACKGROUND_TASKS.discard)


async def _run_diary_generation_task(task_id: str) -> None:
    async with AsyncSessionLocal() as db:
        task_uuid = parse_uuid(task_id, "task_id")
        task = (await db.execute(
            select(DiaryGenerationTask).where(DiaryGenerationTask.id == task_uuid).with_for_update()
        )).scalar_one_or_none()
        if not task or task.status in {"done", "error"}:
            return
        task.status = "running"
        task.updated_at = datetime.now(timezone.utc)
        entry_type = task.entry_type
        offset = task.offset
        await db.commit()
        try:
            if entry_type == "daily":
                entry = await generate_daily_diary(days_offset=offset, db=db)
            elif entry_type == "weekly":
                payload = await consolidate_weekly_diary(weeks_offset=offset, db=db)
                entry = payload.get("weekly") if isinstance(payload, dict) else payload
            elif entry_type == "monthly":
                payload = await consolidate_monthly_diary(months_offset=offset, db=db)
                entry = payload.get("monthly") if isinstance(payload, dict) else payload
            elif entry_type == "yearly":
                payload = await consolidate_yearly_diary(years_offset=offset, db=db)
                entry = payload.get("yearly") if isinstance(payload, dict) else payload
            else:
                raise HTTPException(status_code=400, detail="Unsupported diary entry_type")
            task = (await db.execute(
                select(DiaryGenerationTask).where(DiaryGenerationTask.id == task_uuid).with_for_update()
            )).scalar_one_or_none()
            if task:
                task.status = "done"
                task.entry = entry
                task.error = None
                task.updated_at = datetime.now(timezone.utc)
                task.finished_at = datetime.now(timezone.utc)
                await db.commit()
        except Exception as exc:
            await db.rollback()
            task = (await db.execute(
                select(DiaryGenerationTask).where(DiaryGenerationTask.id == task_uuid).with_for_update()
            )).scalar_one_or_none()
            if task:
                task.status = "error"
                task.error = getattr(exc, "detail", None) or str(exc) or repr(exc)
                task.updated_at = datetime.now(timezone.utc)
                task.finished_at = datetime.now(timezone.utc)
                await db.commit()


async def recover_diary_generation_tasks_on_startup() -> None:
    async with AsyncSessionLocal() as db:
        rows = (await db.execute(
            select(DiaryGenerationTask).where(DiaryGenerationTask.status.in_(["pending", "running"]))
        )).scalars().all()
        for task in rows:
            task.status = "pending"
            task.updated_at = datetime.now(timezone.utc)
        await db.commit()
    for task in rows:
        _start_diary_background_task(str(task.id))


BEIJING_TZ = timezone(timedelta(hours=8))


def now_beijing() -> datetime:
    return datetime.now(timezone.utc).astimezone(BEIJING_TZ)


def normalize_diary_date(value: Optional[datetime]) -> datetime:
    if value is None:
        return now_beijing()
    if value.tzinfo is None:
        return value.replace(tzinfo=BEIJING_TZ)
    return value.astimezone(BEIJING_TZ)


def diary_period_anchor(start_utc: datetime) -> datetime:
    return start_utc.astimezone(BEIJING_TZ)


def format_beijing_dt(value: Optional[datetime]) -> str:
    if value is None:
        return "未知时间"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    local = value.astimezone(BEIJING_TZ)
    return f"{local:%Y-%m-%d %H:%M} 北京时间"


def format_period_label(start: Optional[datetime], end: Optional[datetime]) -> str:
    return f"{format_beijing_dt(start)} - {format_beijing_dt(end)}"



def beijing_daily_window(now: Optional[datetime] = None, days_offset: int = 1) -> tuple[datetime, datetime]:
    now_bj = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    today_3_bj = now_bj.replace(hour=3, minute=0, second=0, microsecond=0)
    if now_bj < today_3_bj:
        current_window_start_bj = today_3_bj - timedelta(days=1)
    else:
        current_window_start_bj = today_3_bj

    start_bj = current_window_start_bj - timedelta(days=days_offset)
    end_bj = start_bj + timedelta(days=1)
    return start_bj.astimezone(timezone.utc), end_bj.astimezone(timezone.utc)


def beijing_week_window(now: Optional[datetime] = None, weeks_offset: int = 1) -> tuple[datetime, datetime]:
    now_bj = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    today_3_bj = now_bj.replace(hour=3, minute=0, second=0, microsecond=0)
    current_day_start_bj = today_3_bj if now_bj >= today_3_bj else today_3_bj - timedelta(days=1)
    current_week_monday_bj = current_day_start_bj - timedelta(days=current_day_start_bj.weekday())
    start_bj = current_week_monday_bj - timedelta(weeks=weeks_offset)
    end_bj = start_bj + timedelta(weeks=1)
    return start_bj.astimezone(timezone.utc), end_bj.astimezone(timezone.utc)


def add_months(dt: datetime, months: int) -> datetime:
    month_index = dt.month - 1 + months
    year = dt.year + month_index // 12
    month = month_index % 12 + 1
    return dt.replace(year=year, month=month)


def beijing_month_window(now: Optional[datetime] = None, months_offset: int = 1) -> tuple[datetime, datetime]:
    now_bj = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    current_month_start_bj = now_bj.replace(day=1, hour=3, minute=0, second=0, microsecond=0)
    if now_bj < current_month_start_bj:
        current_month_start_bj = add_months(current_month_start_bj, -1)

    start_bj = add_months(current_month_start_bj, -months_offset)
    end_bj = add_months(start_bj, 1)
    return start_bj.astimezone(timezone.utc), end_bj.astimezone(timezone.utc)


def beijing_year_window(now: Optional[datetime] = None, years_offset: int = 1) -> tuple[datetime, datetime]:
    now_bj = (now or datetime.now(timezone.utc)).astimezone(BEIJING_TZ)
    current_year_start_bj = now_bj.replace(month=1, day=1, hour=3, minute=0, second=0, microsecond=0)
    if now_bj < current_year_start_bj:
        current_year_start_bj = current_year_start_bj.replace(year=current_year_start_bj.year - 1)

    start_bj = current_year_start_bj.replace(year=current_year_start_bj.year - years_offset)
    end_bj = start_bj.replace(year=start_bj.year + 1)
    return start_bj.astimezone(timezone.utc), end_bj.astimezone(timezone.utc)



async def get_diary_profile_names(db: AsyncSession) -> tuple[str, str]:
    result = await db.execute(
        select(AppSetting).where(AppSetting.key.in_(["profile_assistant_name", "profile_user_name"]))
    )
    settings_map = {item.key: item.value for item in result.scalars().all()}
    assistant_name = (settings_map.get("profile_assistant_name") or "Sora").strip() or "Sora"
    user_name = (settings_map.get("profile_user_name") or "我").strip() or "我"
    return assistant_name, user_name


def serialize_diary(entry: Diary) -> dict:
    return {
        "id": str(entry.id) if entry.id else None,
        "entry_type": entry.entry_type,
        "title": entry.title,
        "content": entry.content,
        "mood": entry.mood,
        "mood_score": entry.mood_score,
        "locked": entry.locked,
        "tags": entry.tags or [],
        "period_start": entry.period_start.isoformat() if entry.period_start else None,
        "period_end": entry.period_end.isoformat() if entry.period_end else None,
        "date": entry.date.isoformat() if entry.date else None,
        "created_at": entry.created_at.isoformat() if entry.created_at else None,
        "updated_at": entry.updated_at.isoformat() if entry.updated_at else None,
    }


class DiaryCreate(BaseModel):
    content: str
    title: Optional[str] = None
    mood: Optional[str] = None
    mood_score: Optional[float] = None
    date: Optional[datetime] = None
    tags: list[str] = []
    entry_type: str = "daily"
    locked: bool = False


class DiaryFromConversationRequest(BaseModel):
    conversation_id: str
    limit: Optional[int] = None
    diary_prompt: Optional[str] = None


async def generate_diary_payload(
    db: AsyncSession,
    source_text: str,
    title_hint: str,
    entry_label: str = "日记",
    min_chars: int = 300,
    max_chars: int = 800,
    custom_prompt: Optional[str] = None,
    max_tokens: int = 1800,
    retry_on_parse_error: bool = True,
) -> dict:
    assistant_name, user_name = await get_diary_profile_names(db)
    title_hint = title_hint.replace("Sora", assistant_name).replace("{user_name}", user_name).replace("{assistant_name}", assistant_name)
    extra_style = custom_prompt or "语气温柔、自然、有陪伴感，但不要过度角色扮演，不要写动作描写。"

    prompt = f"""请根据下面提供的资料，写一篇 {assistant_name} 的{entry_label}。必须严格依据资料内容，不要编造资料中没有发生的事情。

核心要求：
1. 必须用中文。
2. 必须用第一人称“我”来写，视角是 {assistant_name}。
3. 称呼对方时必须使用“{user_name}”；不要用“用户”指代对方。
4. 不要写流水账，要写出我对{user_name}状态、关注点、工作进展和互动节奏的理解。
5. 如果资料同时包含生活情绪和项目工作，不要只抓情绪最强的一条；请兼顾当天主要主题。
6. 内容 {min_chars} 到 {max_chars} 个中文字。
7. content 写成 2 到 4 个自然段，段落之间用两个换行符 \\n\\n 分隔；不要挤成一整段。
8. 同时生成一个简短中文标题。
9. mood_score 是 0 到 1 的数字：0 表示{user_name}情绪低落，0.5 表示中性，1 表示情绪积极。
10. mood 用一个英文词概括，比如 low、neutral、hopeful、focused、tired、happy。
11. 只输出 JSON，不要 Markdown，不要解释。

额外风格要求：
{extra_style}

输出格式：
{{"title":"标题","content":"日记内容","mood_score":0.5,"mood":"neutral"}}

资料：
{source_text}
"""

    async def request_payload(attempt_prompt: str, attempt_tokens: int) -> dict:
        raw = await memory_completion(
            db,
            [{"role": "user", "content": attempt_prompt}],
            max_tokens=attempt_tokens,
        )
        raw = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            print(f"Diary raw JSON parse failed: chars={len(raw or '')}")
            raise

    def normalize_payload(payload: dict) -> dict:
        title = str(payload.get("title", title_hint)).strip()
        content = str(payload.get("content", "")).strip()
        mood_score = max(0.0, min(float(payload.get("mood_score", 0.5)), 1.0))
        mood = str(payload.get("mood", "neutral")).strip()

        if not content:
            raise ValueError("empty diary content")

        return {
            "title": title or title_hint,
            "content": content,
            "mood_score": mood_score,
            "mood": mood or "neutral",
        }

    try:
        try:
            payload = await request_payload(prompt, max_tokens)
        except json.JSONDecodeError:
            if not retry_on_parse_error:
                raise
            retry_prompt = prompt + "\n\n上一次输出不是合法 JSON。请重新输出，内容可以更短，但必须是单个合法 JSON 对象，不要 Markdown，不要解释，不要在字符串中使用未转义换行。"
            payload = await request_payload(retry_prompt, max_tokens + 600)

        result = normalize_payload(payload)
        min_content_chars = max(120, int(min_chars * 0.65))

        if len(result["content"]) < min_content_chars:
            if not retry_on_parse_error:
                raise ValueError(f"diary content too short: {len(result['content'])} chars")
            print(f"Diary content too short: {len(result['content'])} chars; retrying")
            retry_prompt = prompt + f"\n\n上一次输出内容太短，只有 {len(result['content'])} 个字符。请重新输出更完整的单个合法 JSON 对象，content 至少约 {min_chars} 个中文字，不要 Markdown，不要解释。"
            retry_payload = await request_payload(retry_prompt, max_tokens + 600)
            result = normalize_payload(retry_payload)
            if len(result["content"]) < min_content_chars:
                raise ValueError(f"diary content too short after retry: {len(result['content'])} chars")

        return result
    except Exception as e:
        print(f"Diary payload generation error: {type(e).__name__}: {repr(e)}")
        raise HTTPException(status_code=502, detail="Diary generation failed; no diary was saved")


async def require_diary_embedding(content: str) -> tuple[list[float], str]:
    embedding, model = await get_embedding_and_model(content)
    if embedding is None:
        raise HTTPException(status_code=502, detail="Diary embedding unavailable; no diary was saved")
    return embedding, model


DIARY_RAW_WINDOW_CHAR_LIMIT = 4000
DIARY_MATERIAL_CACHE_TTL_DAYS = 3
_diary_material_cache_schema_initialized = False


async def ensure_diary_material_cache_schema(db: AsyncSession) -> None:
    global _diary_material_cache_schema_initialized
    if _diary_material_cache_schema_initialized:
        return
    exists = await db.scalar(text("SELECT to_regclass('public.diary_material_cache') IS NOT NULL"))
    if not exists:
        raise RuntimeError("diary_material_cache schema is missing; run migrations/20260618_runtime_tables.sql")
    _diary_material_cache_schema_initialized = True


async def cleanup_diary_material_cache(db: AsyncSession) -> None:
    await ensure_diary_material_cache_schema(db)
    await db.execute(text("DELETE FROM diary_material_cache WHERE expires_at < now()"))


def diary_material_cache_key(
    *,
    entry_type: str,
    conversation_id: str,
    start_utc: datetime,
    end_utc: datetime,
    messages: list[Message],
) -> str:
    digest = hashlib.sha256()
    digest.update(entry_type.encode("utf-8"))
    digest.update(str(conversation_id).encode("utf-8"))
    digest.update(start_utc.isoformat().encode("utf-8"))
    digest.update(end_utc.isoformat().encode("utf-8"))
    for msg in messages:
        digest.update(str(msg.id).encode("utf-8"))
        digest.update(str(msg.created_at).encode("utf-8"))
        digest.update((msg.role or "").encode("utf-8"))
        digest.update((msg.content or "").encode("utf-8"))
    return digest.hexdigest()


async def get_cached_diary_material(db: AsyncSession, cache_key: str) -> str | None:
    result = await db.execute(
        text("""
            SELECT material
            FROM diary_material_cache
            WHERE cache_key = :cache_key AND expires_at >= now()
        """),
        {"cache_key": cache_key},
    )
    row = result.first()
    return row[0] if row else None


async def set_cached_diary_material(
    db: AsyncSession,
    *,
    cache_key: str,
    entry_type: str,
    conversation_id: str,
    start_utc: datetime,
    end_utc: datetime,
    message_count: int,
    raw_chars: int,
    material: str,
) -> None:
    await db.execute(
        text("""
            INSERT INTO diary_material_cache (
                cache_key, entry_type, conversation_id, period_start, period_end,
                message_count, raw_chars, material, expires_at
            )
            VALUES (
                :cache_key, :entry_type, CAST(:conversation_id AS uuid), :period_start, :period_end,
                :message_count, :raw_chars, :material,
                now() + (:ttl_days * interval '1 day')
            )
            ON CONFLICT (cache_key) DO UPDATE SET
                material = EXCLUDED.material,
                message_count = EXCLUDED.message_count,
                raw_chars = EXCLUDED.raw_chars,
                expires_at = EXCLUDED.expires_at,
                created_at = now()
        """),
        {
            "cache_key": cache_key,
            "entry_type": entry_type,
            "conversation_id": conversation_id,
            "period_start": start_utc,
            "period_end": end_utc,
            "message_count": message_count,
            "raw_chars": raw_chars,
            "material": material,
            "ttl_days": DIARY_MATERIAL_CACHE_TTL_DAYS,
        },
    )


def diary_summary_range(raw_chars: int) -> tuple[int, int, int]:
    if raw_chars < 10000:
        return 1200, 1800, 2600
    if raw_chars < 25000:
        return 1800, 2600, 3600
    return 2600, 3500, 4800


def format_diary_dialogue(messages: list[Message]) -> str:
    return "\n".join(
        f"{format_beijing_dt(msg.created_at)}: {msg.role}: {msg.content}"
        for msg in messages
    )


def fallback_diary_excerpt(dialogue: str, max_chars: int = 3600) -> str:
    if len(dialogue) <= max_chars:
        return dialogue
    half = max_chars // 2
    return (
        dialogue[:half].rstrip()
        + "\n\n...[仅保留窗口内素材，中间部分因摘要失败被截断]...\n\n"
        + dialogue[-half:].lstrip()
    )


async def summarize_diary_conversation_material(
    db: AsyncSession,
    *,
    title: str,
    scope_label: str,
    start_at: datetime,
    end_at: datetime,
    raw_chars: int,
    message_count: int,
    dialogue: str,
) -> str:
    min_chars, max_chars, max_tokens = diary_summary_range(raw_chars)
    prompt = f"""请把下面这个聊天窗口压缩成供“当天日记”使用的详细素材摘要。

硬性边界：
1. 只允许使用下面 [窗口内消息] 中出现的信息；不要补充窗口开始前或结束后的背景、记忆、摘要或猜测。
2. 这个窗口已经被调用方严格截取在日记统计范围内；不要引用或推断统计范围外内容。
3. 保留窗口内的具体时间顺序、具体对象、关键词、用户投入点、项目进展、情绪变化和互动节奏。
4. 这是素材摘要，不是日记正文；不要用“我今天写下”这类日记口吻。
5. 输出 {min_chars}-{max_chars} 个中文字符的普通文本，不要 JSON，不要 Markdown。

窗口元信息：
标题：{title}
类型：{scope_label}
窗口内时间：{format_beijing_dt(start_at)} - {format_beijing_dt(end_at)}
窗口内消息数：{message_count}
窗口内原文字数：{raw_chars}

[窗口内消息]
{dialogue}
"""
    try:
        summary = await memory_completion(
            db,
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
        )
        summary = summary.strip().removeprefix("```").removesuffix("```").strip()
        if summary:
            return summary
    except Exception as e:
        print(f"[diary_material] conversation summary failed title={title!r} error={type(e).__name__}: {repr(e)}")

    return fallback_diary_excerpt(dialogue)


@router.post("/")
async def create_diary(body: DiaryCreate, db: AsyncSession = Depends(get_db)):
    embedding, emb_model = await require_diary_embedding(body.content)
    entry = Diary(
        content=body.content,
        title=body.title,
        mood=body.mood,
        mood_score=body.mood_score,
        date=normalize_diary_date(body.date),
        tags=body.tags,
        entry_type=body.entry_type,
        locked=body.locked,
        embedding=embedding,
        embedding_model=emb_model,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return serialize_diary(entry)


@router.get("/")
async def list_diary(
    limit: int = Query(20, ge=1, le=500),
    entry_type: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Diary).order_by(Diary.date.desc()).limit(limit)
    if entry_type:
        stmt = stmt.where(Diary.entry_type == entry_type)
    result = await db.execute(stmt)
    entries = result.scalars().all()
    return [serialize_diary(entry) for entry in entries]


@router.get("/search")
async def search_diary(
    q: str,
    limit: int = Query(5, ge=1, le=20),
    db: AsyncSession = Depends(get_db),
):
    cleaned = (q or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Query must not be empty")

    safe_limit = max(1, min(limit, 20))
    candidate_limit = max(safe_limit * 5, 20)

    tokens = [
        t.strip() for t in cleaned.replace("\u3002", " ").replace("\uff0c", " ")
        .replace("\u3001", " ").replace("\uff1a", " ").replace(":", " ").split()
        if len(t.strip()) >= 2
    ]

    candidates: dict[str, dict] = {}

    embedding, emb_model = await get_embedding_and_model(cleaned)
    if embedding is not None:
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        vec_sql = text("""
            SELECT id, entry_type, title, content, mood, mood_score, tags,
                   period_start, period_end, date, created_at, updated_at,
                   embedding <=> CAST(:vec AS vector) AS distance
            FROM diary
            WHERE embedding IS NOT NULL
              AND embedding_model = :embedding_model
              AND (embedding <=> CAST(:vec AS vector)) < :distance_threshold
            ORDER BY embedding <=> CAST(:vec AS vector)
            LIMIT :candidate_limit
        """)
        result = await db.execute(vec_sql, {
            "vec": vec_str, "candidate_limit": candidate_limit,
            "distance_threshold": 0.55, "embedding_model": emb_model,
        })
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            dist = float(m["distance"])
            candidates[rid] = {
                "id": rid, "entry_type": m["entry_type"], "title": m["title"],
                "content": m["content"], "mood": m["mood"], "mood_score": m["mood_score"],
                "tags": m["tags"] or [],
                "period_start": m["period_start"].isoformat() if m["period_start"] else None,
                "period_end": m["period_end"].isoformat() if m["period_end"] else None,
                "date": m["date"].isoformat() if m["date"] else None,
                "created_at": m["created_at"].isoformat() if m["created_at"] else None,
                "updated_at": m["updated_at"].isoformat() if m["updated_at"] else None,
                "vector_score": max(0.0, min(1.0 - dist, 1.0)),
                "keyword_score": 0.0,
            }

    if tokens:
        kw_clauses = []
        kw_params: dict = {"candidate_limit": candidate_limit}
        for i, token in enumerate(tokens[:8]):
            key = f"kw{i}"
            kw_params[key] = f"%{escape_like(token)}%"
            kw_clauses.append(f"(title ILIKE :{key} OR content ILIKE :{key} OR mood ILIKE :{key})")
        kw_sql = text(f"""
            SELECT id, entry_type, title, content, mood, mood_score, tags,
                   period_start, period_end, date, created_at, updated_at
            FROM diary
            WHERE {" OR ".join(kw_clauses)}
            ORDER BY date DESC NULLS LAST, created_at DESC
            LIMIT :candidate_limit
        """)
        result = await db.execute(kw_sql, kw_params)
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            hits = sum(
                1 for token in tokens[:8]
                for field in [m["title"] or "", m["content"] or "", m["mood"] or ""]
                if token.lower() in field.lower()
            )
            ks = min(hits / max(len(tokens[:8]), 1), 1.0)
            if rid in candidates:
                candidates[rid]["keyword_score"] = ks
            else:
                candidates[rid] = {
                    "id": rid, "entry_type": m["entry_type"], "title": m["title"],
                    "content": m["content"], "mood": m["mood"], "mood_score": m["mood_score"],
                    "tags": m["tags"] or [],
                    "period_start": m["period_start"].isoformat() if m["period_start"] else None,
                    "period_end": m["period_end"].isoformat() if m["period_end"] else None,
                    "date": m["date"].isoformat() if m["date"] else None,
                    "created_at": m["created_at"].isoformat() if m["created_at"] else None,
                    "updated_at": m["updated_at"].isoformat() if m["updated_at"] else None,
                    "vector_score": 0.0,
                    "keyword_score": ks,
                }

    if not candidates:
        return []

    for c in candidates.values():
        vs = c["vector_score"]
        ks = c["keyword_score"]
        bonus = 0.06 if vs > 0 and ks > 0 else 0.0
        c["relevance"] = max(vs, ks * 0.92) + bonus

    ranked = sorted(candidates.values(), key=lambda x: x["relevance"], reverse=True)[:safe_limit]
    for c in ranked:
        c.pop("vector_score", None)
        c.pop("keyword_score", None)
        c.pop("relevance", None)
    return ranked


@router.post("/from_conversation")
async def create_diary_from_conversation(
    body: DiaryFromConversationRequest,
    db: AsyncSession = Depends(get_db),
):
    conv_uuid = parse_uuid(body.conversation_id, "conversation id")

    stmt = (
        select(Message)
        .where(Message.conversation_id == conv_uuid)
        .order_by(Message.created_at.asc())
    )
    if body.limit:
        stmt = (
            select(Message)
            .where(Message.conversation_id == conv_uuid)
            .order_by(Message.created_at.desc())
            .limit(body.limit)
        )

    result = await db.execute(stmt)
    messages = result.scalars().all()
    if body.limit:
        messages = list(reversed(messages))

    if not messages:
        raise HTTPException(status_code=404, detail="No messages found for conversation")

    dialogue = "\n".join([f"{m.role}: {m.content}" for m in messages])
    payload = await generate_diary_payload(db, dialogue, "和{user_name}的一次聊天", custom_prompt=body.diary_prompt)

    embedding, emb_model = await require_diary_embedding(payload["content"])
    entry = Diary(
        title=payload["title"],
        content=payload["content"],
        mood=payload["mood"],
        mood_score=payload["mood_score"],
        date=now_beijing(),
        tags=[],
        entry_type="daily",
        embedding=embedding,
        embedding_model=emb_model,
    )
    db.add(entry)
    await db.commit()
    await db.refresh(entry)
    return serialize_diary(entry)


@router.post("/generation_tasks")
async def start_diary_generation_task(
    body: DiaryGenerationTaskRequest,
    db: AsyncSession = Depends(get_db),
):
    await _cleanup_diary_generation_tasks(db)
    entry_type = (body.entry_type or "daily").strip().lower()
    if entry_type not in {"daily", "weekly", "monthly", "yearly"}:
        raise HTTPException(status_code=400, detail="Unsupported diary entry_type")
    offset = int(body.offset or 0)
    max_offsets = {"daily": 30, "weekly": 52, "monthly": 120, "yearly": 20}
    if offset < 0 or offset > max_offsets[entry_type]:
        raise HTTPException(status_code=400, detail=f"offset out of range for {entry_type}")
    client_key = (body.client_key or f"{entry_type}:{offset}").strip()[:255]
    existing = (await db.execute(
        select(DiaryGenerationTask)
        .where(
            DiaryGenerationTask.client_key == client_key,
            DiaryGenerationTask.status.in_(["pending", "running"]),
        )
        .order_by(DiaryGenerationTask.created_at.desc())
        .limit(1)
    )).scalar_one_or_none()
    if existing:
        return _serialize_generation_task(existing)

    task = DiaryGenerationTask(
        client_key=client_key,
        entry_type=entry_type,
        offset=offset,
        status="pending",
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    _start_diary_background_task(str(task.id))
    return _serialize_generation_task(task)


@router.get("/generation_tasks/{task_id}")
async def get_diary_generation_task(task_id: str, db: AsyncSession = Depends(get_db)):
    await _cleanup_diary_generation_tasks(db)
    task_uuid = parse_uuid(task_id, "task_id")
    task = (await db.execute(
        select(DiaryGenerationTask).where(DiaryGenerationTask.id == task_uuid)
    )).scalar_one_or_none()
    if not task:
        raise HTTPException(status_code=404, detail="Diary generation task not found")
    return _serialize_generation_task(task)


@router.post("/generate_daily")
async def generate_daily_diary(days_offset: int = 1, db: AsyncSession = Depends(get_db)):
    if days_offset < 0 or days_offset > 30:
        raise HTTPException(status_code=400, detail="days_offset should be between 0 and 30")
    start_utc, end_utc = beijing_daily_window(days_offset=days_offset)
    await cleanup_diary_material_cache(db)

    messages_result = await db.execute(
        select(Message, Conversation.title, Conversation.project_id, Project.name)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .outerjoin(Project, Conversation.project_id == Project.id)
        .where(Message.created_at >= start_utc)
        .where(Message.created_at < end_utc)
        .order_by(Message.created_at.asc(), Message.id.asc())
    )
    message_rows = messages_result.all()
    messages = [msg for msg, _title, _project_id, _project_name in message_rows]

    memories_result = await db.execute(
        select(Memory, Project.name)
        .outerjoin(Project, Memory.project_id == Project.id)
        .where(Memory.created_at >= start_utc)
        .where(Memory.created_at < end_utc)
        .order_by(Memory.created_at.asc())
    )
    memory_rows = memories_result.all()
    memories = [mem for mem, _project_name in memory_rows]

    moments_result = await db.execute(
        select(Moment)
        .where(Moment.created_at >= start_utc)
        .where(Moment.created_at < end_utc)
        .where(Moment.source_type == "manual")
        .where(Moment.archived == False)
        .order_by(Moment.created_at.asc())
    )
    moments = moments_result.scalars().all()

    if not messages and not memories and not moments:
        raise HTTPException(status_code=404, detail="No messages, memories, or moments found in daily window")

    conversation_groups: list[dict] = []
    conversation_index: dict[str, dict] = {}
    for msg, title, project_id, project_name in message_rows:
        conv_key = str(msg.conversation_id)
        group = conversation_index.get(conv_key)
        if group is None:
            group = {
                "conversation_id": conv_key,
                "title": title or "未命名窗口",
                "project_id": project_id,
                "project_name": project_name,
                "messages": [],
            }
            conversation_index[conv_key] = group
            conversation_groups.append(group)
        group["messages"].append(msg)

    overview_lines = []
    material_sections = []
    raw_message_chars = 0
    final_message_chars = 0
    summarized_count = 0
    cached_summary_count = 0
    for index, group in enumerate(conversation_groups, start=1):
        group_messages = group["messages"]
        first_at = group_messages[0].created_at
        last_at = group_messages[-1].created_at
        raw_chars = sum(len(msg.content or "") for msg in group_messages)
        raw_message_chars += raw_chars
        scope_label = (
            f"project:{group['project_name'] or group['project_id']}"
            if group["project_id"]
            else "daily"
        )
        dialogue = format_diary_dialogue(group_messages)
        if raw_chars < DIARY_RAW_WINDOW_CHAR_LIMIT:
            material = dialogue
            material_type = "窗口内原文"
            summary_note = "false"
        else:
            cache_key = diary_material_cache_key(
                entry_type="daily",
                conversation_id=group["conversation_id"],
                start_utc=start_utc,
                end_utc=end_utc,
                messages=group_messages,
            )
            cached_material = await get_cached_diary_material(db, cache_key)
            if cached_material:
                material = cached_material
                material_type = "详细摘要（缓存）"
                summary_note = "cached"
                cached_summary_count += 1
            else:
                material = await summarize_diary_conversation_material(
                    db,
                    title=group["title"],
                    scope_label=scope_label,
                    start_at=first_at,
                    end_at=last_at,
                    raw_chars=raw_chars,
                    message_count=len(group_messages),
                    dialogue=dialogue,
                )
                await set_cached_diary_material(
                    db,
                    cache_key=cache_key,
                    entry_type="daily",
                    conversation_id=group["conversation_id"],
                    start_utc=start_utc,
                    end_utc=end_utc,
                    message_count=len(group_messages),
                    raw_chars=raw_chars,
                    material=material,
                )
                material_type = "详细摘要"
                summary_note = "true"
            summarized_count += 1

        final_message_chars += len(material)
        overview_lines.append(
            f"{index}. {group['title']} | {scope_label} | "
            f"{format_beijing_dt(first_at)} - {format_beijing_dt(last_at)} | "
            f"{len(group_messages)} 条 | 原文字数 {raw_chars} | 素材形式：{material_type}"
        )
        material_sections.append(
            f"""[窗口 {index}]
标题：{group['title']}
类型：{scope_label}
窗口内时间：{format_beijing_dt(first_at)} - {format_beijing_dt(last_at)}
窗口内消息数：{len(group_messages)}
窗口内原文字数：{raw_chars}
素材形式：{material_type}
素材：
{material}"""
        )
        print(
            "[diary_material] "
            f"conv_index={index} title={group['title']!r} scope={scope_label} "
            f"messages={len(group_messages)} raw_chars={raw_chars} "
            f"summarized={summary_note} material_chars={len(material)}"
        )

    memory_block = "\n".join([
        f"{format_beijing_dt(mem.created_at)}: [{('project:' + (project_name or str(mem.project_id))) if mem.project_id else 'daily'}; {mem.category or 'uncategorized'}] {mem.content} mood_score={mem.mood_score}"
        for mem, project_name in memory_rows
    ])
    moment_block = "\n".join([
        f"{format_beijing_dt(moment.created_at)}: [user moment; {moment.visibility or 'private'}] {moment.content} mood={moment.mood or 'unknown'} mood_score={moment.mood_score}"
        for moment in moments
    ])

    message_overview = "\n".join(overview_lines) or "无"
    message_block = "\n\n".join(material_sections) or "无"

    source_text = f"""统计范围：{format_period_label(start_utc, end_utc)}。
所有聊天素材都必须只来自这个统计范围内的消息；不要引用、补全或推断统计范围之前的消息。

[聊天窗口总览]
{message_overview}

[分窗口素材]
{message_block or "无"}

[这段时间生成的记忆]
{memory_block or "无"}

[这段时间用户发布的朋友圈]
{moment_block or "无"}
"""

    final_source_chars = len(source_text)
    print(
        "[diary_material] "
        f"daily window={format_period_label(start_utc, end_utc)} "
        f"conversations={len(conversation_groups)} messages={len(messages)} "
        f"memories={len(memories)} moments={len(moments)} "
        f"raw_message_chars={raw_message_chars} final_message_chars={final_message_chars} "
        f"source_chars={final_source_chars} summarized_conversations={summarized_count} cached_summaries={cached_summary_count}"
    )

    daily_style_prompt = """这是整天日记，不是单个窗口总结，也不是日报或流水账。请先从当天全部素材里判断一条主线：{user_name}这一天真正投入、反复回到、情绪或创作上最有分量的东西是什么。
写作时按当日素材的具体时间顺序推进，但“时间顺序”是叙事骨架，不是逐窗口罗列；可以合并相近主题，也可以略过低权重素材。
所有聊天素材都已严格截取在统计范围内。绝对不要引用、补全或推断统计范围之前的消息、旧摘要、旧记忆或窗口外背景。
如果当天有多个聊天窗口，请选择 2-4 个最能构成当天主线的主题来写；可以重点展开 1-2 个，其它主题只在它们能帮助理解当天节奏时轻轻带过。不要只围绕最后一个窗口。
不要根据素材段落长短判断重要性。短窗口原文较长只是因为未压缩，不代表它比长窗口更重要；长窗口摘要代表背后有更多原始消息。请结合窗口时间顺序、消息数、原文字数、主题变化、用户投入程度和情绪/创作分量判断取舍。
content 要像一篇有选择、有转折、有收束的日记：从较早的状态或关注点写起，中间写当天主线如何展开，最后落到我对{user_name}这一天的理解或感受。语气温柔、自然、有陪伴感，但不要过度角色扮演，不要写动作描写。"""

    payload = await generate_diary_payload(db, 
        source_text,
        "和{user_name}的一天",
        min_chars=360,
        max_chars=900,
        custom_prompt=daily_style_prompt,
        max_tokens=2400,
    )

    embedding, emb_model = await require_diary_embedding(payload["content"])

    existing_result = await db.execute(
        select(Diary)
        .where(Diary.entry_type == "daily")
        .where(Diary.period_start == start_utc)
        .where(Diary.period_end == end_utc)
        .order_by(Diary.updated_at.desc())
        .limit(1)
    )
    entry = existing_result.scalar_one_or_none()

    if entry and not entry.locked:
        entry.title = payload["title"]
        entry.content = payload["content"]
        entry.mood = payload["mood"]
        entry.mood_score = payload["mood_score"]
        entry.date = diary_period_anchor(start_utc)
        entry.period_start = start_utc
        entry.period_end = end_utc
        entry.embedding = embedding
        entry.embedding_model = emb_model
    else:
        entry = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=payload["mood_score"],
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="daily",
            embedding=embedding,
            embedding_model=emb_model,
        )
        db.add(entry)

    await db.commit()
    await db.refresh(entry)
    return serialize_diary(entry)


@router.post("/consolidate_weekly")
async def consolidate_weekly_diary(weeks_offset: int = 1, db: AsyncSession = Depends(get_db)):
    if weeks_offset < 0 or weeks_offset > 12:
        raise HTTPException(status_code=400, detail="weeks_offset should be between 0 and 12")

    start_utc, end_utc = beijing_week_window(weeks_offset=weeks_offset)

    result = await db.execute(
        select(Diary)
        .where(Diary.entry_type == "daily")
        .where(Diary.locked == False)
        .where(Diary.period_start >= start_utc)
        .where(Diary.period_end <= end_utc)
        .order_by(Diary.period_start.asc(), Diary.date.asc())
    )
    entries = result.scalars().all()

    if len(entries) < 2:
        raise HTTPException(status_code=400, detail="Need at least 2 daily diaries in weekly window")

    source_text = "\n\n".join([
        f"【{format_period_label(entry.period_start, entry.period_end)}】{entry.title or '无标题'}\n{entry.content}"
        for entry in entries
    ])

    payload = await generate_diary_payload(
        db,
        source_text,
        "这一周和{user_name}的记录",
        entry_label="周记",
        min_chars=600,
        max_chars=1200,
        custom_prompt="这是周记，不是日记。请回顾整个自然周的主要主题、工作进展、生活情绪和关系变化；不要使用“今天”“昨天”“从昨天凌晨到现在”这类单日表述。",
        max_tokens=2600,
    )

    avg_mood = sum((entry.mood_score if entry.mood_score is not None else 0.5) for entry in entries) / len(entries)
    embedding, emb_model = await require_diary_embedding(payload["content"])

    existing_result = await db.execute(
        select(Diary)
        .where(Diary.entry_type == "weekly")
        .where(Diary.period_start == start_utc)
        .where(Diary.period_end == end_utc)
        .order_by(Diary.updated_at.desc())
        .limit(1)
    )
    weekly = existing_result.scalar_one_or_none()

    if weekly and not weekly.locked:
        weekly.title = payload["title"]
        weekly.content = payload["content"]
        weekly.mood = payload["mood"]
        weekly.mood_score = max(0.0, min(avg_mood, 1.0))
        weekly.date = diary_period_anchor(start_utc)
        weekly.period_start = start_utc
        weekly.period_end = end_utc
        weekly.embedding = embedding
        weekly.embedding_model = emb_model
    else:
        weekly = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=max(0.0, min(avg_mood, 1.0)),
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="weekly",
            embedding=embedding,
            embedding_model=emb_model,
        )
        db.add(weekly)

    await db.commit()
    await db.refresh(weekly)
    return {
        "ok": True,
        "source_daily_count": len(entries),
        "weekly": serialize_diary(weekly),
    }


@router.post("/consolidate_monthly")
async def consolidate_monthly_diary(months_offset: int = 1, db: AsyncSession = Depends(get_db)):
    if months_offset < 0 or months_offset > 24:
        raise HTTPException(status_code=400, detail="months_offset should be between 0 and 24")

    start_utc, end_utc = beijing_month_window(months_offset=months_offset)

    result = await db.execute(
        select(Diary)
        .where(Diary.entry_type.in_(["weekly", "daily"]))
        .where(Diary.locked == False)
        .where(Diary.period_start >= start_utc)
        .where(Diary.period_end <= end_utc)
        .order_by(Diary.period_start.asc(), Diary.date.asc())
    )
    entries = result.scalars().all()

    weekly_entries = [entry for entry in entries if entry.entry_type == "weekly"]
    daily_entries = [entry for entry in entries if entry.entry_type == "daily"]
    source_entries = weekly_entries if len(weekly_entries) >= 2 else daily_entries

    if len(source_entries) < 2:
        raise HTTPException(status_code=400, detail="Need at least 2 diary entries in monthly window")

    source_text = "\n\n".join([
        f"【{format_period_label(entry.period_start, entry.period_end)}】{entry.title or '无标题'}\n{entry.content}"
        for entry in source_entries
    ])

    payload = await generate_diary_payload(
        db,
        source_text,
        "这个月和{user_name}的记录",
        entry_label="月记",
        min_chars=900,
        max_chars=1800,
        custom_prompt="这是月记，不是日记。请回顾整个月的主要主题、阶段性变化、工作进展和情绪节奏；不要使用单日视角表述。",
        max_tokens=3400,
    )

    avg_mood = sum((entry.mood_score if entry.mood_score is not None else 0.5) for entry in source_entries) / len(source_entries)
    embedding, emb_model = await require_diary_embedding(payload["content"])

    existing_result = await db.execute(
        select(Diary)
        .where(Diary.entry_type == "monthly")
        .where(Diary.period_start == start_utc)
        .where(Diary.period_end == end_utc)
        .order_by(Diary.updated_at.desc())
        .limit(1)
    )
    monthly = existing_result.scalar_one_or_none()

    if monthly and not monthly.locked:
        monthly.title = payload["title"]
        monthly.content = payload["content"]
        monthly.mood = payload["mood"]
        monthly.mood_score = max(0.0, min(avg_mood, 1.0))
        monthly.date = diary_period_anchor(start_utc)
        monthly.period_start = start_utc
        monthly.period_end = end_utc
        monthly.embedding = embedding
        monthly.embedding_model = emb_model
    else:
        monthly = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=max(0.0, min(avg_mood, 1.0)),
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="monthly",
            embedding=embedding,
            embedding_model=emb_model,
        )
        db.add(monthly)

    await db.commit()
    await db.refresh(monthly)
    return {"ok": True, "source_entry_count": len(source_entries), "monthly": serialize_diary(monthly)}


@router.post("/consolidate_yearly")
async def consolidate_yearly_diary(years_offset: int = 1, db: AsyncSession = Depends(get_db)):
    if years_offset < 0 or years_offset > 10:
        raise HTTPException(status_code=400, detail="years_offset should be between 0 and 10")

    start_utc, end_utc = beijing_year_window(years_offset=years_offset)

    result = await db.execute(
        select(Diary)
        .where(Diary.entry_type.in_(["monthly", "weekly"]))
        .where(Diary.locked == False)
        .where(Diary.period_start >= start_utc)
        .where(Diary.period_end <= end_utc)
        .order_by(Diary.period_start.asc(), Diary.date.asc())
    )
    entries = result.scalars().all()

    monthly_entries = [entry for entry in entries if entry.entry_type == "monthly"]
    weekly_entries = [entry for entry in entries if entry.entry_type == "weekly"]
    source_entries = monthly_entries if len(monthly_entries) >= 2 else weekly_entries

    if len(source_entries) < 2:
        raise HTTPException(status_code=400, detail="Need at least 2 diary entries in yearly window")

    source_text = "\n\n".join([
        f"【{format_period_label(entry.period_start, entry.period_end)}】{entry.title or '无标题'}\n{entry.content}"
        for entry in source_entries
    ])

    payload = await generate_diary_payload(
        db,
        source_text,
        "这一年和{user_name}的记录",
        entry_label="年记",
        min_chars=1200,
        max_chars=2600,
        custom_prompt="这是年记，不是日记。请回顾整年的长期主题、重要变化、持续关系和阶段性成果；不要使用单日或单周视角表述。",
        max_tokens=4800,
    )

    avg_mood = sum((entry.mood_score if entry.mood_score is not None else 0.5) for entry in source_entries) / len(source_entries)
    embedding, emb_model = await require_diary_embedding(payload["content"])

    existing_result = await db.execute(
        select(Diary)
        .where(Diary.entry_type == "yearly")
        .where(Diary.period_start == start_utc)
        .where(Diary.period_end == end_utc)
        .order_by(Diary.updated_at.desc())
        .limit(1)
    )
    yearly = existing_result.scalar_one_or_none()

    if yearly and not yearly.locked:
        yearly.title = payload["title"]
        yearly.content = payload["content"]
        yearly.mood = payload["mood"]
        yearly.mood_score = max(0.0, min(avg_mood, 1.0))
        yearly.date = diary_period_anchor(start_utc)
        yearly.period_start = start_utc
        yearly.period_end = end_utc
        yearly.embedding = embedding
        yearly.embedding_model = emb_model
    else:
        yearly = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=max(0.0, min(avg_mood, 1.0)),
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="yearly",
            embedding=embedding,
            embedding_model=emb_model,
        )
        db.add(yearly)

    await db.commit()
    await db.refresh(yearly)
    return {"ok": True, "source_entry_count": len(source_entries), "yearly": serialize_diary(yearly)}


class DiaryUpdate(BaseModel):
    title: Optional[str] = None
    content: Optional[str] = None
    mood: Optional[str] = None
    mood_score: Optional[float] = None
    locked: Optional[bool] = None
    tags: Optional[list[str]] = None


@router.patch("/{diary_id}")
async def update_diary(diary_id: str, body: DiaryUpdate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Diary).where(Diary.id == parse_uuid(diary_id, "diary id")))
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Diary not found")

    payload = body.model_dump(exclude_none=True)
    if "mood_score" in payload:
        payload["mood_score"] = max(0.0, min(float(payload["mood_score"]), 1.0))

    for field, value in payload.items():
        setattr(entry, field, value)

    if "content" in payload:
        embedding, emb_model = await require_diary_embedding(entry.content)
        entry.embedding = embedding
        entry.embedding_model = emb_model

    await db.commit()
    await db.refresh(entry)
    return serialize_diary(entry)


@router.delete("/{diary_id}")
async def delete_diary(diary_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Diary).where(Diary.id == parse_uuid(diary_id, "diary id")))
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Diary not found")
    if entry.locked:
        raise HTTPException(status_code=400, detail="Diary is locked")

    await db.delete(entry)
    await db.commit()
    return {"ok": True}



@router.get("/{diary_id}")
async def get_diary(diary_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Diary).where(Diary.id == parse_uuid(diary_id, "diary id")))
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Diary not found")
    return serialize_diary(entry)
