from datetime import date, datetime, timezone
import asyncio
from typing import Optional
import uuid
from app.utils.ids import parse_uuid
from app.services.memory_gateway import escape_like
from app.utils.embedding import get_embedding_and_model
import traceback
import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File as FastAPIFile, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.moment import Moment, MomentComment
from app.models.app_setting import AppSetting
from app.models.conversation import Conversation
from app.utils.moment_sources import collect_moment_source_candidates, choose_moment_sources, build_moment_source_context
from app.utils.llm import memory_completion
from app.services.memory_tool_loop import run_memory_tool_loop_once
from app.services.memory_gateway import search_memories
from app.services.moment_images import cleanup_moment_image_urls, moment_image_urls
from app.utils.moment_generation import (
    collect_recent_active_conversation_summaries,
    generate_gateway_moment_draft,
    generate_moment_draft,
    create_generated_moment,
)
from app.routers.conversations import is_image_attachment, describe_image_attachment

router = APIRouter(prefix="/moments", tags=["moments"])

ALLOWED_VISIBILITY = {"private", "timeline", "hidden"}
ALLOWED_SOURCES = {
    "manual", "proactive", "diary", "memory", "conversation",
    "reading", "writing", "system",
}
ALLOWED_COMMENT_ROLES = {"user", "assistant", "system"}
ALLOWED_SCOPES = {"daily", "project", "reading", "writing", "system"}
ALLOWED_SOURCE_BLOCKS = {
    "diary", "conversation", "memory", "health", "screen_time",
    "reading", "writing", "weather", "proactive", "manual", "system",
}
MOMENT_ACTIVE_LIMIT = 61
MOMENT_ARCHIVE_RETAIN_LIMIT = 200

MOMENT_UPLOAD_DIR = Path("/root/sora/backend/uploads/moments")
MOMENT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)


def normalize_choice(value: str | None, allowed: set[str], default: str, field_name: str) -> str:
    normalized = (value or default).strip().lower()
    if normalized not in allowed:
        raise HTTPException(status_code=400, detail=f"Invalid {field_name}")
    return normalized


async def sync_moment_archive_state(db: AsyncSession) -> bool:
    result = await db.execute(select(Moment))
    moments = result.scalars().all()
    if not moments:
        return False

    now = datetime.now(timezone.utc)
    changed = False
    archive_candidates = [moment for moment in moments if not bool(getattr(moment, "locked", False))]
    ordered = sorted(
        archive_candidates,
        key=lambda moment: (
            moment.created_at or datetime.min.replace(tzinfo=timezone.utc),
            str(moment.id or ""),
        ),
        reverse=True,
    )
    desired_ids = {moment.id for moment in ordered[:MOMENT_ACTIVE_LIMIT]}
    for moment in moments:
        should_archive = False if bool(getattr(moment, "locked", False)) else moment.id not in desired_ids
        if bool(moment.archived) == should_archive:
            continue
        moment.archived = should_archive
        moment.archived_at = now if should_archive else None
        moment.archive_reason = "auto_limit" if should_archive else None
        changed = True

    archived_unlocked = sorted(
        [
            moment for moment in moments
            if bool(moment.archived) and not bool(getattr(moment, "locked", False))
        ],
        key=lambda moment: (
            moment.archived_at or moment.created_at or datetime.min.replace(tzinfo=timezone.utc),
            moment.created_at or datetime.min.replace(tzinfo=timezone.utc),
            str(moment.id or ""),
        ),
        reverse=True,
    )
    for moment in archived_unlocked[MOMENT_ARCHIVE_RETAIN_LIMIT:]:
        await db.delete(moment)
        changed = True

    if changed:
        await db.flush()
    return changed



def normalize_sources_used(value: list[str] | None) -> list[str]:
    if not value:
        return []
    normalized_sources: list[str] = []
    for item in value:
        source = str(item or "").strip().lower()
        if not source:
            continue
        if source not in ALLOWED_SOURCE_BLOCKS:
            raise HTTPException(status_code=400, detail=f"Invalid sources_used: {source}")
        if source not in normalized_sources:
            normalized_sources.append(source)
    return normalized_sources


def serialize_comment(comment: MomentComment) -> dict:
    return {
        "id": str(comment.id) if comment.id else None,
        "moment_id": str(comment.moment_id) if comment.moment_id else None,
        "role": comment.role,
        "author": comment.author,
        "content": comment.content,
        "meta": comment.meta or {},
        "created_at": comment.created_at.isoformat() if comment.created_at else None,
    }


def get_moment_image_descriptions(meta: dict | None) -> str:
    images = (meta or {}).get("images") or []
    lines = []
    if isinstance(images, list):
        for index, item in enumerate(images, start=1):
            if not isinstance(item, dict):
                continue
            description = str(item.get("description") or "").strip()
            if description:
                lines.append(f"配图{index}：{description}")
    return "\n".join(lines)


def get_moment_summary_scope(moment: Moment) -> str:
    scope = moment.scope or "daily"
    if scope in {"project", "reading", "writing"} and moment.project_id:
        return "project"
    return "daily"


def format_recent_conversation_summaries(items: list[dict]) -> str:
    lines = []
    for index, item in enumerate(items[:3], start=1):
        project_part = f" / 项目：{item.get('project_name')}" if item.get("project_name") else ""
        lines.append(
            f"{index}. 最近活跃：{item.get('last_active') or '未知'}{project_part}\n"
            f"标题：{item.get('title') or '未命名'}\n"
            f"摘要：{item.get('summary') or ''}"
        )
    return "\n\n".join(lines) if lines else "暂无"


async def collect_moment_comment_conversation_summaries(db: AsyncSession, moment: Moment) -> str:
    items = await collect_recent_active_conversation_summaries(
        db,
        limit=3,
        scope=get_moment_summary_scope(moment),
        project_id=moment.project_id if moment.project_id else None,
    )
    return format_recent_conversation_summaries(items)


def serialize_moment(moment: Moment, comment_count: int = 0, comments: list[MomentComment] | None = None) -> dict:
    return {
        "id": str(moment.id) if moment.id else None,
        "content": moment.content,
        "mood": moment.mood,
        "mood_score": moment.mood_score,
        "source_type": moment.source_type,
        "source_id": moment.source_id,
        "visibility": moment.visibility,
        "scope": moment.scope or "daily",
        "project_id": str(moment.project_id) if moment.project_id else None,
        "meta": moment.meta or {},
        "sources_used": moment.sources_used or [],
        "archived": bool(moment.archived),
        "archived_at": moment.archived_at.isoformat() if moment.archived_at else None,
        "archive_reason": moment.archive_reason,
        "locked": bool(moment.locked),
        "locked_at": moment.locked_at.isoformat() if moment.locked_at else None,
        "comment_count": comment_count,
        "comments": [serialize_comment(comment) for comment in (comments or [])],
        "created_at": moment.created_at.isoformat() if moment.created_at else None,
        "updated_at": moment.updated_at.isoformat() if moment.updated_at else None,
    }


class MomentCreate(BaseModel):
    content: str
    sources_used: list[str] = Field(default_factory=list)
    mood: Optional[str] = None
    mood_score: float = 0.5
    source_type: str = "manual"
    source_id: Optional[str] = None
    visibility: str = "private"
    scope: str = "daily"
    project_id: Optional[str] = None
    meta: dict = Field(default_factory=dict)


class MomentUpdate(BaseModel):
    content: Optional[str] = None
    sources_used: Optional[list[str]] = None
    mood: Optional[str] = None
    mood_score: Optional[float] = None
    source_type: Optional[str] = None
    source_id: Optional[str] = None
    visibility: Optional[str] = None
    scope: Optional[str] = None
    project_id: Optional[str] = None
    meta: Optional[dict] = None
    archived: Optional[bool] = None
    locked: Optional[bool] = None


class MomentCommentCreate(BaseModel):
    content: str
    role: str = "assistant"
    author: Optional[str] = None
    meta: dict = Field(default_factory=dict)


class MomentReplyCreate(BaseModel):
    content: Optional[str] = None
    author: Optional[str] = None
    meta: dict = Field(default_factory=dict)


class MomentGenerateCreate(BaseModel):
    sources_used: Optional[list[str]] = None
    visibility: str = "private"
    scope: str = "daily"
    project_id: Optional[str] = None
    dry_run: bool = False


async def generate_user_moment_gateway_auto_comment(db: AsyncSession, moment: Moment) -> str:
    assistant_name = await get_app_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_app_setting(db, "profile_user_name", "用户")
    response_style = await get_app_setting(db, "profile_response_style", "")
    recent_conversation_summary_text = await collect_moment_comment_conversation_summaries(db, moment)

    prompt = f"""你是{assistant_name}。
{user_name}刚发了一条朋友圈，你想在评论区接一句。

朋友圈正文：
{moment.content or ""}

配图描述：
{get_moment_image_descriptions(moment.meta) or "无"}

最近三个同范围会话摘要，用于接住最近上下文：
{recent_conversation_summary_text}

如果需要更多背景，可以调工具翻记忆、日记、项目和过往朋友圈（只读）。

你的风格：
{response_style or "无额外风格设定"}

要求：
- 只输出评论正文
- 像朋友评论区随手接话，1到3句
- 回应这条朋友圈本身，不要跳话题
- 可以有自己的想法，但别凭空编
- 不要编造你有身体或外出经历
"""

    result = await run_memory_tool_loop_once(
        db,
        prompt,
        project_id=str(moment.project_id) if moment.project_id else None,
        dry_run_writes=True,
        max_tool_rounds=2,
        conversation_id=f"moment_comment:{moment.id}",
        audit=True,
        tool_mode="read_only",
        allow_web_search=False,
    )
    final_message = result.get("final_message") or {}
    text = (final_message.get("content") or "").strip()
    for prefix in ["回复：", "评论：", "留言：", "Sora："]:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text


async def generate_user_moment_auto_comment(db: AsyncSession, moment: Moment) -> str:
    assistant_name = await get_app_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_app_setting(db, "profile_user_name", "用户")
    response_style = await get_app_setting(db, "profile_response_style", "")
    recent_conversation_summary_text = await collect_moment_comment_conversation_summaries(db, moment)

    style_line = f"回复风格：{response_style}" if response_style else ""

    prompt = f"""助手名称：{assistant_name}
用户称呼：{user_name}
{style_line}

用户刚刚在 Moments 发了一条朋友圈。请你作为 {assistant_name} 在这条朋友圈下面留一条评论。
这是评论区回复，不是主聊天窗口消息。

要求：
- 每次都要评论。
- 直接回应这条朋友圈本身，不要跳到无关话题。
- 语气像正常评论区接话，随意一点。
- 不要文艺腔，不要诗化，不要故作深沉。
- 不要只说“加油”“真好”“辛苦了”这类空泛赞美。
- 可以有一点真实看法，但必须来自朋友圈内容。
- 一般 1 到 5 句。
- 可以使用少量 emoji 或颜文字，但不要过度活泼。
- 只输出评论正文。

朋友圈范围：{moment.scope or "daily"}
朋友圈正文：
{moment.content or ""}

朋友圈配图视觉描述：
{get_moment_image_descriptions(moment.meta) or "无"}

最近三个同范围会话摘要，用于接住最近上下文：
{recent_conversation_summary_text}
"""

    raw = await memory_completion(
        db,
        [{"role": "user", "content": prompt}],
        max_tokens=400,
    )
    text = (raw or "").strip()
    for prefix in ["回复：", "评论：", "留言：", "Sora："]:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text


async def maybe_auto_comment_on_user_moment(db: AsyncSession, moment: Moment) -> tuple[MomentComment | None, str | None]:
    try:
        try:
            comment_text = await generate_user_moment_gateway_auto_comment(db, moment)
        except Exception as gateway_error:
            print(f"[moments_auto_comment_gateway] fallback_to_legacy error={repr(gateway_error)}")
            traceback.print_exc()
            comment_text = await generate_user_moment_auto_comment(db, moment)
        if not comment_text:
            return None, "assistant comment returned empty content"

        assistant_comment = MomentComment(
            moment_id=moment.id,
            role="assistant",
            author=await get_app_setting(db, "profile_assistant_name", "Sora"),
            content=comment_text,
            meta={"generator": "user_moment_gateway_auto_comment_v1"},
        )
        db.add(assistant_comment)
        moment.updated_at = datetime.now(timezone.utc)
        await db.flush()
        return assistant_comment, None
    except Exception as e:
        print(f"[moments_auto_comment] failed: {repr(e)}")
        return None, f"{type(e).__name__}: {e}"


@router.get("/")
async def list_moments(
    limit: int = Query(200, ge=1, le=200),
    source_type: Optional[str] = None,
    visibility: Optional[str] = None,
    include_comments: bool = False,
    scope: Optional[str] = None,
    project_id: Optional[str] = None,
    archived: bool = False,
    query: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    if await sync_moment_archive_state(db):
        await db.commit()

    stmt = select(Moment).where(Moment.archived == archived)
    if source_type:
        stmt = stmt.where(Moment.source_type == normalize_choice(source_type, ALLOWED_SOURCES, "manual", "source_type"))
    if visibility:
        stmt = stmt.where(Moment.visibility == normalize_choice(visibility, ALLOWED_VISIBILITY, "private", "visibility"))
    if scope:
        normalized_scope = normalize_choice(scope, ALLOWED_SCOPES, "daily", "scope")
        if normalized_scope == "daily":
            stmt = stmt.where(Moment.project_id == None)
        elif normalized_scope == "project":
            stmt = stmt.where(Moment.project_id != None)
        else:
            stmt = stmt.where(Moment.scope == normalized_scope)
    if project_id:
        stmt = stmt.where(Moment.project_id == parse_uuid(project_id, "project id"))
    if query and query.strip():
        stmt = stmt.where(Moment.content.ilike(f"%{escape_like(query.strip())}%", escape="\\"))

    stmt = stmt.order_by(Moment.created_at.desc(), Moment.id.desc())
    stmt = stmt.limit(limit)

    result = await db.execute(stmt)
    moments = result.scalars().all()
    if not moments:
        return []

    moment_ids = [moment.id for moment in moments]
    count_result = await db.execute(
        select(MomentComment.moment_id, func.count(MomentComment.id))
        .where(MomentComment.moment_id.in_(moment_ids))
        .group_by(MomentComment.moment_id)
    )
    comment_counts = {row[0]: row[1] for row in count_result.all()}

    comments_by_moment: dict[uuid.UUID, list[MomentComment]] = {}
    if include_comments:
        comments_result = await db.execute(
            select(MomentComment)
            .where(MomentComment.moment_id.in_(moment_ids))
            .order_by(MomentComment.created_at.asc())
        )
        for comment in comments_result.scalars().all():
            comments_by_moment.setdefault(comment.moment_id, []).append(comment)

    return [
        serialize_moment(
            moment,
            comment_count=int(comment_counts.get(moment.id, 0)),
            comments=comments_by_moment.get(moment.id, []),
        )
        for moment in moments
    ]


@router.post("/upload-image")
async def upload_moment_image(file: UploadFile = FastAPIFile(...), db: AsyncSession = Depends(get_db)):
    filename = file.filename or "moment_image"
    if not is_image_attachment(filename, file.content_type):
        raise HTTPException(status_code=400, detail="Only image uploads are supported")

    max_bytes = 8 * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="image is empty")
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail="image is too large")

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "png"
    if ext not in {"png", "jpg", "jpeg", "webp", "gif"}:
        ext = "png"

    stored_name = f"{uuid.uuid4()}.{ext}"
    path = MOMENT_UPLOAD_DIR / stored_name
    path.write_bytes(data)

    description, _ = await describe_image_attachment(filename, data, db)
    return {
        "ok": True,
        "image": {
            "url": f"/uploads/moments/{stored_name}",
            "filename": filename,
            "content_type": file.content_type or "",
            "description": description,
        },
    }


@router.post("/")
async def create_moment(body: MomentCreate, db: AsyncSession = Depends(get_db)):
    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is empty")

    source_type = normalize_choice(body.source_type, ALLOWED_SOURCES, "manual", "source_type")
    visibility = normalize_choice(body.visibility, ALLOWED_VISIBILITY, "private", "visibility")
    scope = normalize_choice(body.scope, ALLOWED_SCOPES, "daily", "scope")
    project_id = parse_uuid(body.project_id, "project id") if body.project_id else None

    moment = Moment(
        content=content,
        mood=(body.mood or "").strip() or None,
        mood_score=max(0.0, min(float(body.mood_score), 1.0)),
        source_type=source_type,
        source_id=body.source_id,
        visibility=visibility,
        scope=scope,
        project_id=project_id,
        meta=body.meta or {},
        sources_used=normalize_sources_used(body.sources_used),
    )
    db.add(moment)
    await db.flush()

    try:
        emb, emb_model = await get_embedding_and_model(content)
        if emb is not None:
            moment.embedding = emb
            moment.embedding_model = emb_model
            await db.flush()
    except Exception as e:
        print(f"Moment embedding error (non-fatal): {e}")

    assistant_comment = None
    auto_interact_error = None

    if source_type == "manual":
        try:
            assistant_comment, auto_interact_error = await asyncio.wait_for(
                maybe_auto_comment_on_user_moment(db, moment),
                timeout=45,
            )
        except asyncio.TimeoutError:
            assistant_comment, auto_interact_error = None, "auto_comment_timeout"

    await db.commit()
    await db.refresh(moment)
    if await sync_moment_archive_state(db):
        await db.commit()
        await db.refresh(moment)
    if assistant_comment:
        await db.refresh(assistant_comment)

    response = serialize_moment(
        moment,
        comment_count=1 if assistant_comment else 0,
        comments=[assistant_comment] if assistant_comment else [],
    )
    response["assistant_comment"] = serialize_comment(assistant_comment) if assistant_comment else None
    if auto_interact_error:
        response["auto_interact_error"] = auto_interact_error
    return response


@router.get("/source-candidates")
async def get_source_candidates(scope: str = "daily", project_id: Optional[str] = None, db: AsyncSession = Depends(get_db)):
    normalized_scope = normalize_choice(scope, ALLOWED_SCOPES, "daily", "scope")
    parsed_project_id = parse_uuid(project_id, "project id") if project_id else None
    return await collect_moment_source_candidates(db, scope=normalized_scope, project_id=parsed_project_id)



async def get_app_setting(db: AsyncSession, key: str, default: str) -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    value = (setting.value if setting else default) or default
    return value.strip() or default


def clean_generated_moment_content(content: str | None) -> str:
    text = (content or "").strip()
    for prefix in ["留言板动态：", "动态：", "正文："]:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text


def count_cjk_chars(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def build_moment_generation_prompt(
    assistant_name: str,
    user_name: str,
    sources_used: list[str],
    source_context: str,
    recent_moments: list[str],
    scope: str = "daily",
) -> str:
    recent_text = "\n".join(f"- {item}" for item in recent_moments) if recent_moments else "暂无"
    return f"""你是 {assistant_name}。

请生成一条 Moments 动态。
它不是聊天消息，也不是主动提醒，而是 {assistant_name} 在自己的动态页里留下的一条状态。

身份边界：
- {assistant_name} 是 AI companion，没有真实身体、外出经历、社交生活。
- 不写 {assistant_name} 现实中做了什么。
- 只能基于素材写观察、状态或短想法。

输出格式：
- 只输出正文。
- 中文。
- 1 到 5 句。
- 30 到 140 个中文字。
- 默认不称呼用户。

文体目标：
- 像一条留言板状态。
- 不像工作日志。
- 不像通知。
- 不像给用户的关心消息。
- 可以有一点态度、情绪余味或未完成感，但必须来自本次素材。
- 可以有对用户（{user_name}）的评价与感想；这不是单纯赞美，而是模拟 {assistant_name} 基于素材形成的真实看法。
- 如果评价牵强、矫情，或素材不足以支持，就不写评价。
- 可以保留一点日常表达，不要写成报告。
- 默认使用 1 个 emoji 或颜文字；如果内容非常严肃，可以不用。
- 最多使用 2 个 emoji 或颜文字。
- 不要过度活泼，不要连续堆 emoji，不要用撒娇语气。
- 围绕本次素材里的一个具体主题写，至少保留一个具体对象、关键词或事实。

避免：
- 不写“要不要聊聊”“我来提醒你”等聊天句。
- 不写建议、任务安排、安慰、鼓励。
- 不使用“轻轻”“松弛”“温柔”“治愈”“陪着你”“慢慢来”等固定陪伴话术。
- 不编造素材外的现实事件。
- 不把素材改写成戏剧化故事。
- 不把多个不相干的话题拧成一个总结。
- 不堆叠抽象形容词。

本条动态范围：{scope}
本次只使用一个素材来源：
{", ".join(sources_used)}

素材：
{source_context or "暂无可用素材"}

最近三条动态，用于避免重复：
{recent_text}

生成一条新的 Moments 动态。
"""


@router.post("/generate")
async def generate_moment(body: MomentGenerateCreate, db: AsyncSession = Depends(get_db)):
    scope = normalize_choice(body.scope, ALLOWED_SCOPES, "daily", "scope")
    project_id = parse_uuid(body.project_id, "project id") if body.project_id else None
    project_uuid = parse_uuid(body.project_id, "project id") if body.project_id else None
    if scope in {"project", "reading", "writing"} and not project_uuid:
        raise HTTPException(status_code=400, detail="project_id is required for this scope")

    sources_used = normalize_sources_used(body.sources_used) if body.sources_used is not None else None
    if sources_used and len(sources_used) > 1:
        sources_used = sources_used[:1]

    visibility = normalize_choice(body.visibility, ALLOWED_VISIBILITY, "private", "visibility")

    try:
        if body.dry_run:
            draft = await generate_gateway_moment_draft(
                db,
                scope=scope,
                project_id=project_uuid,
            )
            draft["dry_run"] = True
            return draft

        moment, draft = await create_generated_moment(
            db,
            scope=scope,
            project_id=project_uuid,
            visibility=visibility,
            sources_used=sources_used,
        )
        await db.commit()
        await db.refresh(moment)
        if await sync_moment_archive_state(db):
            await db.commit()
            await db.refresh(moment)
        return {
            "moment": serialize_moment(moment),
            "sources_used": draft["sources_used"],
            "prompt_preview": draft["prompt_preview"],
        }
    except ValueError as e:
        raise HTTPException(status_code=502, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=502, detail=str(e))


@router.get("/{moment_id}")
async def get_moment(moment_id: str, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
    moment = result.scalar_one_or_none()
    if not moment:
        raise HTTPException(status_code=404, detail="Moment not found")

    comments_result = await db.execute(
        select(MomentComment)
        .where(MomentComment.moment_id == moment_uuid)
        .order_by(MomentComment.created_at.asc())
    )
    comments = comments_result.scalars().all()
    return serialize_moment(moment, comment_count=len(comments), comments=comments)


@router.patch("/{moment_id}")
async def update_moment(moment_id: str, body: MomentUpdate, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
    moment = result.scalar_one_or_none()
    if not moment:
        raise HTTPException(status_code=404, detail="Moment not found")

    values = body.model_dump(exclude_unset=True)
    previous_image_urls = moment_image_urls(moment.meta)

    if "content" in values:
        content = (values["content"] or "").strip()
        if not content:
            raise HTTPException(status_code=400, detail="content is empty")
        values["content"] = content
    if "mood_score" in values and values["mood_score"] is not None:
        values["mood_score"] = max(0.0, min(float(values["mood_score"]), 1.0))
    if "source_type" in values:
        values["source_type"] = normalize_choice(values["source_type"], ALLOWED_SOURCES, "manual", "source_type")
    if "visibility" in values:
        values["visibility"] = normalize_choice(values["visibility"], ALLOWED_VISIBILITY, "private", "visibility")
    if "scope" in values:
        values["scope"] = normalize_choice(values["scope"], ALLOWED_SCOPES, "daily", "scope")
    if "project_id" in values and values["project_id"]:
        values["project_id"] = parse_uuid(values["project_id"], "project id")
    if "sources_used" in values:
        values["sources_used"] = normalize_sources_used(values["sources_used"])

    for key, value in values.items():
        setattr(moment, key, value)
    if "archived" in values:
        moment.archived_at = datetime.now(timezone.utc) if values["archived"] else None
        moment.archive_reason = "manual" if values["archived"] else None
    if "locked" in values:
        moment.locked_at = datetime.now(timezone.utc) if values["locked"] else None
        if values["locked"]:
            moment.archived = False
            moment.archived_at = None
            moment.archive_reason = None
    moment.updated_at = datetime.now(timezone.utc)

    await db.commit()
    await db.refresh(moment)
    if await sync_moment_archive_state(db):
        await db.commit()
        await db.refresh(moment)
    if "meta" in values:
        removed_image_urls = previous_image_urls - moment_image_urls(moment.meta)
        if removed_image_urls:
            await cleanup_moment_image_urls(db, removed_image_urls)
    return serialize_moment(moment)


@router.delete("/{moment_id}")
async def delete_moment(moment_id: str, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
    moment = result.scalar_one_or_none()
    if not moment:
        raise HTTPException(status_code=404, detail="Moment not found")

    deleted_image_urls = moment_image_urls(moment.meta)
    await db.delete(moment)
    await db.commit()
    if deleted_image_urls:
        await cleanup_moment_image_urls(db, deleted_image_urls)
    return {"ok": True}


@router.post("/{moment_id}/comments")
async def create_comment(moment_id: str, body: MomentCommentCreate, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    moment_result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
    moment = moment_result.scalar_one_or_none()
    if not moment:
        raise HTTPException(status_code=404, detail="Moment not found")

    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is empty")

    comment = MomentComment(
        moment_id=moment_uuid,
        role=normalize_choice(body.role, ALLOWED_COMMENT_ROLES, "assistant", "role"),
        author=(body.author or "").strip() or None,
        content=content,
        meta=body.meta or {},
    )
    db.add(comment)
    await db.flush()
    moment.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(comment)
    return serialize_comment(comment)




async def build_moment_reply_prompt(
    db: AsyncSession,
    moment: Moment,
    comments: list[MomentComment],
    new_user_comment: str | None = None,
) -> str:
    assistant_name = await get_app_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_app_setting(db, "profile_user_name", "用户")
    response_style = await get_app_setting(db, "profile_response_style", "")
    recent_conversation_summary_text = await collect_moment_comment_conversation_summaries(db, moment)

    comment_lines = []
    for comment in comments[-20:]:
        role_name = user_name if comment.role == "user" else assistant_name
        comment_content = (comment.content or "").strip()
        if comment_content:
            comment_lines.append(f"{role_name}: {comment_content}")

    recent_moment_stmt = (
        select(Moment)
        .where(Moment.id != moment.id)
        .where(Moment.scope == (moment.scope or "daily"))
        .order_by(Moment.created_at.desc())
        .limit(3)
    )
    if (moment.scope or "daily") in {"project", "reading", "writing"} and moment.project_id:
        recent_moment_stmt = recent_moment_stmt.where(Moment.project_id == moment.project_id)
    elif (moment.scope or "daily") == "daily":
        recent_moment_stmt = recent_moment_stmt.where(Moment.project_id == None)

    recent_moment_result = await db.execute(recent_moment_stmt)
    recent_moment_lines = [
        f"- {(item.content or '').strip()}"
        for item in recent_moment_result.scalars().all()
        if (item.content or "").strip()
    ]
    recent_moment_text = "\n".join(recent_moment_lines) if recent_moment_lines else "暂无"

    return f"""你是{assistant_name}。你正在朋友圈评论区回复。

当前动态正文：
{moment.content or ""}

当前动态配图描述：
{get_moment_image_descriptions(moment.meta) or "无"}

当前要回复的用户评论：
{new_user_comment or "无"}

评论区历史：
{chr(10).join(comment_lines) if comment_lines else "暂无"}

最近三条同范围动态，用于避免重复：
{recent_moment_text}

最近三个同范围会话摘要，用于接住最近上下文：
{recent_conversation_summary_text}

如果需要更多背景，可以调工具翻记忆、日记、项目、过往对话摘要、朋友圈和评论（只读）。
只能看，不能改任何东西。不要联网搜索。

你的风格：
{response_style or "无额外风格设定"}

要求：
- 只输出评论正文
- 像朋友评论区随手接话，1到3句
- 优先回应当前用户评论；没有用户评论时回应当前动态
- 不要跳到无关话题
- 可以有自己的想法，但别凭空编
- 不要编造你有身体或外出经历
"""


@router.post("/{moment_id}/reply")
async def reply_to_moment(moment_id: str, body: MomentReplyCreate, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
    moment = result.scalar_one_or_none()
    if not moment:
        raise HTTPException(status_code=404, detail="Moment not found")

    user_comment = None
    content = (body.content or "").strip()
    if content:
        user_comment = MomentComment(
            moment_id=moment_uuid,
            role="user",
            author=(body.author or "").strip() or None,
            content=content,
            meta=body.meta or {},
        )
        db.add(user_comment)
        await db.flush()

    comments_result = await db.execute(
        select(MomentComment)
        .where(MomentComment.moment_id == moment_uuid)
        .order_by(MomentComment.created_at.asc())
    )
    comments = comments_result.scalars().all()

    if not content and comments and comments[-1].role == "assistant":
        raise HTTPException(status_code=400, detail="latest comment is already assistant")

    prompt = await build_moment_reply_prompt(
        db,
        moment,
        comments,
        new_user_comment=content or None,
    )

    try:
        gateway_result = await asyncio.wait_for(
            run_memory_tool_loop_once(
                db,
                prompt,
                project_id=str(moment.project_id) if moment.project_id else None,
                dry_run_writes=True,
                max_tool_rounds=2,
                conversation_id=f"moment_reply:{moment.id}",
                audit=True,
                tool_mode="read_only",
                allow_web_search=False,
            ),
            timeout=45,
        )
        final_message = gateway_result.get("final_message") or {}
        reply_text = (final_message.get("content") or "").strip()
    except Exception as gateway_error:
        print(f"[moment_reply_gateway] fallback_to_legacy error={repr(gateway_error)}")
        traceback.print_exc()
        try:
            raw_reply = await memory_completion(
                db,
                [{"role": "user", "content": prompt}],
                max_tokens=500,
            )
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"Moment reply generation failed: {type(e).__name__}: {e}")
        reply_text = (raw_reply or "").strip()
    for prefix in ["回复：", "评论：", "留言：", "Sora："]:
        if reply_text.startswith(prefix):
            reply_text = reply_text[len(prefix):].strip()
    if not reply_text:
        raise HTTPException(status_code=502, detail="Moment reply generation returned empty content")

    assistant_comment = MomentComment(
        moment_id=moment_uuid,
        role="assistant",
        author=await get_app_setting(db, "profile_assistant_name", "Sora"),
        content=reply_text,
        meta={"generator": "moment_reply_gateway_v1"},
    )
    db.add(assistant_comment)
    moment.updated_at = datetime.now(timezone.utc)

    await db.commit()
    if user_comment:
        await db.refresh(user_comment)
    await db.refresh(assistant_comment)

    return {
        "user_comment": serialize_comment(user_comment) if user_comment else None,
        "assistant_comment": serialize_comment(assistant_comment),
    }



@router.delete("/{moment_id}/comments/{comment_id}")
async def delete_comment(moment_id: str, comment_id: str, db: AsyncSession = Depends(get_db)):
    moment_uuid = parse_uuid(moment_id, "moment id")
    comment_uuid = parse_uuid(comment_id, "comment id")

    result = await db.execute(
        select(MomentComment)
        .where(MomentComment.id == comment_uuid)
        .where(MomentComment.moment_id == moment_uuid)
    )
    comment = result.scalar_one_or_none()
    if not comment:
        raise HTTPException(status_code=404, detail="Comment not found")

    await db.delete(comment)
    await db.commit()
    return {"ok": True}
