"""Reader annotations REST API: margin highlights + inline thread (版聊) with AI reply.

The AI reply runs the read-only tool loop (so Sora can consult memory/diary/other
annotations) with the full persona + user background injected, tuned for an in-depth
discussion about the book (not a short moment-style quip).
"""
from datetime import datetime, timezone
from typing import Any, Optional
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.book import Book, BookChapter, Annotation, AnnotationComment
from app.models.app_setting import AppSetting
from app.utils.ids import parse_uuid
from app.utils.embedding import get_embedding_and_model
from app.routers.conversations import build_base_system_prompt, build_profile_background_prompt
from app.services.memory_tool_loop import run_memory_tool_loop_once

router = APIRouter(prefix="/annotations", tags=["annotations"])

CONTEXT_WINDOW_CHARS = 320  # surrounding text on each side of the anchor for AI context
client_diagnostic_logger = logging.getLogger("sora.client_diagnostics")


class ClientDiagnostic(BaseModel):
    event: str
    message: Optional[str] = None
    stack: Optional[str] = None
    component_stack: Optional[str] = None
    occurred_at: Optional[str] = None
    platform: Optional[str] = None
    path: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)


@router.post("/client-diagnostics")
async def record_client_diagnostic(body: ClientDiagnostic):
    payload = body.model_dump()
    payload["event"] = payload["event"][:100]
    if payload.get("message"):
        payload["message"] = payload["message"][:3000]
    if payload.get("stack"):
        payload["stack"] = payload["stack"][:16000]
    if payload.get("component_stack"):
        payload["component_stack"] = payload["component_stack"][:12000]
    client_diagnostic_logger.error(
        "[client-diagnostic] %s",
        json.dumps(payload, ensure_ascii=False, default=str),
    )
    return {"ok": True}


async def _all_settings(db: AsyncSession) -> dict:
    rows = (await db.execute(select(AppSetting))).scalars().all()
    return {r.key: (r.value or "") for r in rows}


def serialize_annotation(ann: Annotation, comment_count: int = 0) -> dict:
    return {
        "annotation_id": str(ann.id),
        "book_id": str(ann.book_id),
        "chapter_index": ann.chapter_index,
        "anchor_text": ann.anchor_text,
        "start_offset": ann.start_offset,
        "end_offset": ann.end_offset,
        "note": ann.note,
        "source": ann.source,
        "comment_count": comment_count,
        "created_at": ann.created_at.isoformat() if ann.created_at else None,
        "updated_at": ann.updated_at.isoformat() if ann.updated_at else None,
    }


def serialize_comment(c: AnnotationComment) -> dict:
    return {
        "comment_id": str(c.id),
        "annotation_id": str(c.annotation_id),
        "role": c.role,
        "author": c.author,
        "content": c.content,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("")
async def list_annotations(
    book_id: str,
    chapter: Optional[int] = Query(None, ge=0),
    db: AsyncSession = Depends(get_db),
):
    bid = parse_uuid(book_id, "book_id")
    stmt = select(Annotation).where(Annotation.book_id == bid)
    if chapter is not None:
        stmt = stmt.where(Annotation.chapter_index == chapter)
    stmt = stmt.order_by(Annotation.chapter_index.asc(), Annotation.created_at.asc())
    anns = (await db.execute(stmt)).scalars().all()
    counts = {}
    if anns:
        cres = await db.execute(
            select(AnnotationComment.annotation_id, func.count(AnnotationComment.id))
            .where(AnnotationComment.annotation_id.in_([a.id for a in anns]))
            .group_by(AnnotationComment.annotation_id)
        )
        counts = {r[0]: int(r[1]) for r in cres.all()}
    return {"ok": True, "count": len(anns), "items": [serialize_annotation(a, counts.get(a.id, 0)) for a in anns]}


class AnnotationCreate(BaseModel):
    book_id: str
    chapter_index: int = Field(ge=0)
    anchor_text: str = Field(min_length=1, max_length=4000)
    start_offset: Optional[int] = Field(None, ge=0)
    end_offset: Optional[int] = Field(None, ge=0)
    note: Optional[str] = Field(None, max_length=20000)


@router.post("")
async def create_annotation(body: AnnotationCreate, db: AsyncSession = Depends(get_db)):
    bid = parse_uuid(body.book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    chapter = (await db.execute(
        select(BookChapter).where(
            BookChapter.book_id == bid,
            BookChapter.chapter_index == body.chapter_index,
        )
    )).scalar_one_or_none()
    if not chapter:
        raise HTTPException(status_code=404, detail="chapter not found")
    anchor = (body.anchor_text or "").strip()
    if not anchor:
        raise HTTPException(status_code=400, detail="anchor_text required")
    if (body.start_offset is None) != (body.end_offset is None):
        raise HTTPException(status_code=400, detail="start_offset and end_offset must be provided together")
    if body.start_offset is not None and body.end_offset is not None:
        if body.start_offset >= body.end_offset or body.end_offset > len(chapter.content):
            raise HTTPException(status_code=400, detail="annotation offsets are outside the chapter")
        if chapter.content[body.start_offset:body.end_offset].strip() != anchor:
            raise HTTPException(status_code=409, detail="annotation text no longer matches the chapter")
    note = (body.note or "").strip() or None

    embedding, embedding_model = await get_embedding_and_model((anchor + "\n" + (note or "")).strip())
    ann = Annotation(
        book_id=bid,
        chapter_index=body.chapter_index,
        anchor_text=anchor,
        start_offset=body.start_offset,
        end_offset=body.end_offset,
        note=note,
        source="user",
        embedding=embedding,
        embedding_model=embedding_model,
        meta={"created_by": "reader_ui"},
    )
    db.add(ann)
    await db.commit()
    await db.refresh(ann)
    return {"ok": True, "item": serialize_annotation(ann, 0)}


@router.delete("/{annotation_id}")
async def delete_annotation(annotation_id: str, db: AsyncSession = Depends(get_db)):
    aid = parse_uuid(annotation_id, "annotation_id")
    ann = (await db.execute(select(Annotation).where(Annotation.id == aid))).scalar_one_or_none()
    if not ann:
        raise HTTPException(status_code=404, detail="annotation not found")
    await db.execute(delete(Annotation).where(Annotation.id == aid))  # cascade removes comments
    await db.commit()
    return {"ok": True, "deleted": annotation_id}


@router.get("/{annotation_id}/comments")
async def list_comments(annotation_id: str, db: AsyncSession = Depends(get_db)):
    aid = parse_uuid(annotation_id, "annotation_id")
    ann = (await db.execute(select(Annotation).where(Annotation.id == aid))).scalar_one_or_none()
    if not ann:
        raise HTTPException(status_code=404, detail="annotation not found")
    rows = (await db.execute(
        select(AnnotationComment).where(AnnotationComment.annotation_id == aid).order_by(AnnotationComment.created_at.asc())
    )).scalars().all()
    return {"ok": True, "annotation": serialize_annotation(ann, len(rows)), "items": [serialize_comment(c) for c in rows]}


class CommentCreate(BaseModel):
    content: str = Field(min_length=1, max_length=20000)


async def _surrounding_text(db: AsyncSession, ann: Annotation) -> str:
    chapter = (await db.execute(
        select(BookChapter).where(BookChapter.book_id == ann.book_id, BookChapter.chapter_index == ann.chapter_index)
    )).scalar_one_or_none()
    if not chapter or not chapter.content:
        return ann.anchor_text
    content = chapter.content
    if ann.start_offset is not None and 0 <= ann.start_offset <= len(content):
        start = max(0, ann.start_offset - CONTEXT_WINDOW_CHARS)
        end = min(len(content), (ann.end_offset or ann.start_offset) + CONTEXT_WINDOW_CHARS)
        return content[start:end]
    pos = content.find(ann.anchor_text)
    if pos >= 0:
        return content[max(0, pos - CONTEXT_WINDOW_CHARS):pos + len(ann.anchor_text) + CONTEXT_WINDOW_CHARS]
    return content[:CONTEXT_WINDOW_CHARS * 2]


async def _build_reply_prompt(db: AsyncSession, ann: Annotation, book: Book, comments: list, new_user_text: str) -> tuple[str, str]:
    saved = await _all_settings(db)
    assistant_name = (saved.get("profile_assistant_name") or "Sora").strip() or "Sora"
    user_name = (saved.get("profile_user_name") or "用户").strip() or "用户"
    base_system = build_base_system_prompt(saved)
    profile_bg = build_profile_background_prompt(saved)
    surrounding = await _surrounding_text(db, ann)

    if ann.source == "ai":
        anchor_intro = f"你（Sora）在预读阶段自动划出来的一句原文（这条划线和批注都是你自己在读这本书时留下的，不是{user_name}划的、也不是{user_name}写的）"
        note_block = f"你（Sora）在这条自动划线时同时写下的批注（不是{user_name}写的）：\n{ann.note or '（当时只划了线，没有写批注）'}"
    else:
        anchor_intro = f"{user_name}划的一句原文"
        note_block = f"{user_name}对这句话写的批注：\n{ann.note or '（没有批注，只是划了线）'}"

    lines = []
    for c in comments[-20:]:
        who = user_name if c.role == "user" else assistant_name
        if (c.content or "").strip():
            lines.append(f"{who}: {c.content.strip()}")

    system_parts = [base_system]
    if profile_bg:
        system_parts.append(profile_bg)
    system_extra = "\n\n".join(system_parts)

    user_prompt = f"""你正在和{user_name}一起共读《{book.title}》{('（作者：' + book.author + '）') if book.author else ''}，在书页空白处的批注气泡里深入讨论这本书。这不是朋友圈随手评论，而是围绕文本的认真交流。

你的主要注意力放在这句原文和它的上下文上。{user_name}的个人背景只是参考——只在真的和这段内容相关时才轻轻带一下，绝不要主动把话题往{user_name}的生活/状态/情绪上引，更不要为了"贴近{user_name}"而生硬联系。

{anchor_intro}：
{ann.anchor_text}

这句话在书中的上下文（前后段落）：
{surrounding}

{note_block}

这条划线气泡里的讨论历史：
{chr(10).join(lines) if lines else "暂无"}

{user_name}刚刚说：
{new_user_text}

如果需要更多背景来支撑讨论，可以调只读工具（翻记忆、日记、项目、过往对话摘要、朋友圈、以及这本书或其他书的划线）。只能看，不能改任何东西，不要联网搜索。

要求：
- **言简意赅优先**：能一句话讲清楚的绝不用一段话，宁少不啰嗦。深度体现在**观察的精准**上，不是字数。
- 有深度、有你自己的见解、联想或感受——但**别为了显得在讲道理而凑字数**、别把一个点翻来覆去从多个角度重说、别加"总之"/"这也让我想到"式的收束段
- 紧扣这句原文和它的上下文，接住{user_name}的话往下聊，基于文本别凭空编造情节
- 不要整段复述原文，不要跳到与这本书无关的话题，也不要主动往{user_name}的生活/状态上引
- 只输出你要说的话本身，不要加"回复："之类前缀
- **长度参考**：{user_name}问得短的回复 1-3 句；问题真复杂需要展开时至多 5-6 句。不要每次都写满"""
    return system_extra, user_prompt


@router.post("/{annotation_id}/comments")
async def add_comment(annotation_id: str, body: CommentCreate, db: AsyncSession = Depends(get_db)):
    aid = parse_uuid(annotation_id, "annotation_id")
    ann = (await db.execute(select(Annotation).where(Annotation.id == aid))).scalar_one_or_none()
    if not ann:
        raise HTTPException(status_code=404, detail="annotation not found")
    text = (body.content or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="content required")
    book = (await db.execute(select(Book).where(Book.id == ann.book_id))).scalar_one_or_none()

    history = (await db.execute(
        select(AnnotationComment).where(AnnotationComment.annotation_id == aid).order_by(AnnotationComment.created_at.asc())
    )).scalars().all()

    user_comment = AnnotationComment(annotation_id=aid, role="user", author=None, content=text, meta={"source": "reader_ui"})
    db.add(user_comment)
    await db.flush()

    reply_text = None
    reply_error = None
    try:
        system_extra, prompt = await _build_reply_prompt(db, ann, book, list(history), text)
        result = await run_memory_tool_loop_once(
            db,
            prompt,
            project_id=None,
            dry_run_writes=True,
            max_tool_rounds=2,
            conversation_id=f"annotation:{ann.id}",
            audit=True,
            tool_mode="read_only",
            allow_web_search=False,
            system_extra=system_extra,
        )
        final_message = result.get("final_message") or {}
        reply_text = (final_message.get("content") or "").strip()
        for prefix in ["回复：", "评论：", "留言：", f"{await _assistant_name(db)}："]:
            if reply_text.startswith(prefix):
                reply_text = reply_text[len(prefix):].strip()
    except Exception as exc:
        reply_error = repr(exc)
        print(f"[annotation_reply] failed: {reply_error}")

    assistant_comment = None
    if reply_text:
        assistant_comment = AnnotationComment(
            annotation_id=aid, role="assistant", author=await _assistant_name(db),
            content=reply_text, meta={"generator": "annotation_reply_v2_toolloop"},
        )
        db.add(assistant_comment)

    ann.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(user_comment)
    if assistant_comment:
        await db.refresh(assistant_comment)

    items = [serialize_comment(user_comment)]
    if assistant_comment:
        items.append(serialize_comment(assistant_comment))
    return {"ok": True, "items": items, "reply_error": reply_error}


async def _assistant_name(db: AsyncSession) -> str:
    row = (await db.execute(select(AppSetting).where(AppSetting.key == "profile_assistant_name"))).scalar_one_or_none()
    return (row.value if row and row.value else "").strip() or "Sora"
