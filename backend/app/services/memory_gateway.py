from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Any
import json
import uuid

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, or_, text, case

from app.models.memory import Memory
from app.models.conversation import Conversation, Message
from app.models.project import Project
from app.models.app_setting import AppSetting
from app.utils.embedding import get_embedding, get_embedding_and_model
from app.utils.memory_errors import log_memory_error
from app.utils.llm import memory_completion
from app.utils.memory_inject import (
    _emotion_query,
    _touch_injected_memories,
    format_memories_for_prompt,
    get_relevant_memories,
    query_likely_needs_memory,
    query_likely_needs_project_memory,
)


def _dt(value: datetime | None) -> str | None:
    if not value:
        return None
    local_tz = ZoneInfo("Asia/Shanghai")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(local_tz).isoformat()


def _memory_state(memory: Memory) -> str:
    tags = set(memory.tags or [])
    if memory.locked:
        return "locked"
    if (
        memory.category == "consolidated"
        or (memory.source or "") == "consolidation"
        or "consolidated" in tags
        or "auto_consolidated" in tags
        or "manual_consolidated" in tags
    ):
        return "consolidated"
    return "active"


def memory_to_tool_item(memory: Memory) -> dict[str, Any]:
    return {
        "id": str(memory.id),
        "content": memory.content,
        "summary": memory.summary,
        "scope": "project" if memory.project_id else "daily",
        "project_id": str(memory.project_id) if memory.project_id else None,
        "state": _memory_state(memory),
        "source": memory.source,
        "source_id": memory.source_id,
        "category": memory.category,
        "tags": memory.tags or [],
        "heat": float(memory.heat or 0.0),
        "mood_score": float(memory.mood_score or 0.5),
        "valence": float(memory.valence or 0.5),
        "arousal": float(memory.arousal or 0.3),
        "activation_count": int(memory.activation_count or 0),
        "last_active": _dt(memory.last_active),
        "created_at": _dt(memory.__dict__.get("created_at")),
        "content_updated_at": _dt(memory.__dict__.get("content_updated_at")),
        "updated_at": _dt(memory.__dict__.get("updated_at")),
    }


_memory_source_schema_initialized = False


async def ensure_memory_source_schema(db: AsyncSession) -> None:
    global _memory_source_schema_initialized
    if _memory_source_schema_initialized:
        return
    exists = await db.scalar(text("SELECT to_regclass('public.memory_sources') IS NOT NULL"))
    if not exists:
        raise RuntimeError("memory_sources schema is missing; run migrations/20260618_runtime_tables.sql")
    await db.execute(text(
        "ALTER TABLE memory_sources "
        "ADD COLUMN IF NOT EXISTS conversation_title TEXT"
    ))
    await db.execute(text("""
        UPDATE memory_sources ms
        SET conversation_title = c.title
        FROM conversations c
        WHERE ms.conversation_id = c.id
          AND COALESCE(ms.conversation_title, '') = ''
          AND COALESCE(c.title, '') <> ''
    """))
    _memory_source_schema_initialized = True

async def complete_pending_memory_sources(
    db: AsyncSession,
    conversation_id: str | uuid.UUID,
    anchor_message_id: str | uuid.UUID,
    assistant_message_id: str | uuid.UUID,
) -> dict[str, Any]:
    """Complete source rows captured when save_memory ran.

    The source row already contains a frozen user-side window. This function
    only appends the explicitly identified assistant response, so later turns
    can never expand an earlier memory source.
    """
    await ensure_memory_source_schema(db)
    try:
        conversation_uuid = uuid.UUID(str(conversation_id))
        anchor_uuid = uuid.UUID(str(anchor_message_id))
        assistant_uuid = uuid.UUID(str(assistant_message_id))
    except (TypeError, ValueError):
        return {"count": 0, "project_ids": []}

    assistant_result = await db.execute(
        select(Message)
        .where(Message.id == assistant_uuid)
        .where(Message.conversation_id == conversation_uuid)
        .where(Message.role == "assistant")
    )
    assistant = assistant_result.scalar_one_or_none()
    if assistant is None:
        return {"count": 0, "project_ids": []}

    pending_result = await db.execute(
        text("""
            SELECT
                ms.id, ms.source_message_ids, ms.context_before, ms.quote,
                ms.source_type, m.project_id
            FROM memory_sources ms
            JOIN memories m ON m.id = ms.memory_id
            WHERE ms.conversation_id = CAST(:conversation_id AS uuid)
              AND ms.anchor_message_id = CAST(:anchor_message_id AS uuid)
              AND ms.capture_status = 'pending_assistant'
            FOR UPDATE OF ms
        """),
        {
            "conversation_id": str(conversation_uuid),
            "anchor_message_id": str(anchor_uuid),
        },
    )

    completed = 0
    project_ids: set[str | None] = set()
    pending_groups = pending_result.fetchall()
    for row in pending_groups:
        data = row._mapping
        message_ids = [str(item) for item in (data["source_message_ids"] or [])]
        if str(assistant_uuid) not in message_ids:
            message_ids.append(str(assistant_uuid))
        context_after = _source_text(assistant.content or "")
        context_text = _source_text("\n".join(
            part for part in [
                data["context_before"] or "",
                data["quote"] or "",
                context_after,
            ]
            if part
        ))
        await db.execute(
            text("""
                UPDATE memory_sources
                SET source_message_ids = CAST(:source_message_ids AS jsonb),
                    assistant_message_id = CAST(:assistant_message_id AS uuid),
                    context_after = :context_after,
                    context_text = :context_text,
                    capture_status = 'complete',
                    capture_error = ''
                WHERE id = CAST(:source_id AS uuid)
                  AND capture_status = 'pending_assistant'
            """),
            {
                "source_message_ids": json.dumps(message_ids, ensure_ascii=False),
                "assistant_message_id": str(assistant_uuid),
                "context_after": context_after,
                "context_text": context_text,
                "source_id": str(data["id"]),
            },
        )
        if data["source_type"] == "save_memory":
            project_ids.add(str(data["project_id"]) if data["project_id"] else None)
        completed += 1
        embed_text = (context_text or data["quote"] or "").strip()
        if embed_text:
            try:
                emb, emb_model = await get_embedding_and_model(embed_text)
                if emb is not None:
                    vec_str = "[" + ",".join(str(x) for x in emb) + "]"
                    await db.execute(
                        text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
                        {"vec": vec_str, "model": emb_model, "sid": str(data["id"])},
                    )
            except Exception:
                pass

    return {
        "count": completed,
        "project_ids": sorted(project_ids, key=lambda value: value or ""),
    }


async def settle_pending_memory_sources_user_only(
    db: AsyncSession,
    conversation_id: str | uuid.UUID,
    anchor_message_id: str | uuid.UUID,
    reason: str = "assistant_unavailable",
) -> dict[str, Any]:
    """Finalize pending source rows without assistant context.

    User-side source context is already durable and sufficient for recall.
    This fallback prevents assistant persistence/completion failures from
    blocking the existing automatic consolidation pipeline.
    """
    await ensure_memory_source_schema(db)
    try:
        conversation_uuid = uuid.UUID(str(conversation_id))
        anchor_uuid = uuid.UUID(str(anchor_message_id))
    except (TypeError, ValueError):
        return {"count": 0, "project_ids": []}

    pending_result = await db.execute(
        text("""
            SELECT ms.id, ms.source_type, m.project_id
            FROM memory_sources ms
            JOIN memories m ON m.id = ms.memory_id
            WHERE ms.conversation_id = CAST(:conversation_id AS uuid)
              AND ms.anchor_message_id = CAST(:anchor_message_id AS uuid)
              AND ms.capture_status = 'pending_assistant'
            FOR UPDATE OF ms
        """),
        {
            "conversation_id": str(conversation_uuid),
            "anchor_message_id": str(anchor_uuid),
        },
    )

    settled = 0
    project_ids: set[str | None] = set()
    for row in pending_result.fetchall():
        data = row._mapping
        await db.execute(
            text("""
                UPDATE memory_sources
                SET capture_status = 'user_only',
                    capture_error = :capture_error
                WHERE id = CAST(:source_id AS uuid)
                  AND capture_status = 'pending_assistant'
            """),
            {
                "capture_error": _source_text(reason, 500),
                "source_id": str(data["id"]),
            },
        )
        if data["source_type"] == "save_memory":
            project_ids.add(str(data["project_id"]) if data["project_id"] else None)
        settled += 1

    return {
        "count": settled,
        "project_ids": sorted(project_ids, key=lambda value: value or ""),
    }


async def recover_stale_pending_memory_sources(
    db: AsyncSession,
    stale_after_minutes: int = 10,
    limit: int = 100,
) -> dict[str, Any]:
    """Recover durable pending source rows left behind by an interrupted task."""
    await ensure_memory_source_schema(db)
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=max(1, stale_after_minutes))
    pending_result = await db.execute(
        text("""
            SELECT conversation_id, anchor_message_id, MIN(created_at) AS pending_created_at
            FROM memory_sources
            WHERE capture_status = 'pending_assistant'
              AND created_at <= :cutoff
            GROUP BY conversation_id, anchor_message_id
            ORDER BY MIN(created_at) ASC
            LIMIT :limit
        """),
        {"cutoff": cutoff, "limit": max(1, min(int(limit or 100), 500))},
    )

    completed = 0
    user_only = 0
    project_ids: set[str | None] = set()
    pending_groups = pending_result.fetchall()
    for row in pending_groups:
        conversation_id = row._mapping["conversation_id"]
        anchor_message_id = row._mapping["anchor_message_id"]
        pending_created_at = row._mapping["pending_created_at"]

        if conversation_id and anchor_message_id:
            anchor_result = await db.execute(
                select(Message)
                .where(Message.id == anchor_message_id)
                .where(Message.conversation_id == conversation_id)
                .where(Message.role == "user")
            )
            anchor = anchor_result.scalar_one_or_none()
            if anchor is not None:
                next_user_at = await db.scalar(
                    select(Message.created_at)
                    .where(Message.conversation_id == conversation_id)
                    .where(Message.role == "user")
                    .where(Message.created_at > anchor.created_at)
                    .order_by(Message.created_at.asc(), Message.id.asc())
                    .limit(1)
                )
                assistant_stmt = (
                    select(Message)
                    .where(Message.conversation_id == conversation_id)
                    .where(Message.role == "assistant")
                    .where(Message.created_at >= pending_created_at)
                    .where(
                        text(
                            "COALESCE((messages.meta->>'hidden')::boolean, false) = false"
                        )
                    )
                    .order_by(Message.created_at.asc(), Message.id.asc())
                    .limit(1)
                )
                if next_user_at is not None:
                    assistant_stmt = assistant_stmt.where(Message.created_at < next_user_at)
                assistant = (await db.execute(assistant_stmt)).scalar_one_or_none()
                if assistant is not None:
                    result = await complete_pending_memory_sources(
                        db,
                        conversation_id=conversation_id,
                        anchor_message_id=anchor_message_id,
                        assistant_message_id=assistant.id,
                    )
                    completed += int(result.get("count") or 0)
                    project_ids.update(result.get("project_ids") or [])
                    continue

            result = await settle_pending_memory_sources_user_only(
                db,
                conversation_id=conversation_id,
                anchor_message_id=anchor_message_id,
                reason="stale_pending_recovery: assistant_not_found",
            )
            user_only += int(result.get("count") or 0)
            project_ids.update(result.get("project_ids") or [])
            continue

        orphan_result = await db.execute(
            text("""
                SELECT ms.id, ms.source_type, m.project_id
                FROM memory_sources ms
                JOIN memories m ON m.id = ms.memory_id
                WHERE ms.capture_status = 'pending_assistant'
                  AND ms.created_at <= :cutoff
                  AND ms.conversation_id IS NOT DISTINCT FROM CAST(:conversation_id AS uuid)
                  AND ms.anchor_message_id IS NOT DISTINCT FROM CAST(:anchor_message_id AS uuid)
                FOR UPDATE OF ms
            """),
            {
                "cutoff": cutoff,
                "conversation_id": str(conversation_id) if conversation_id else None,
                "anchor_message_id": str(anchor_message_id) if anchor_message_id else None,
            },
        )
        for orphan in orphan_result.fetchall():
            data = orphan._mapping
            await db.execute(
                text("""
                    UPDATE memory_sources
                    SET capture_status = 'user_only',
                        capture_error = 'stale_pending_recovery: missing_anchor'
                    WHERE id = CAST(:source_id AS uuid)
                      AND capture_status = 'pending_assistant'
                """),
                {"source_id": str(data["id"])},
            )
            if data["source_type"] == "save_memory":
                project_ids.add(str(data["project_id"]) if data["project_id"] else None)
            user_only += 1

    return {
        "scanned_groups": len(pending_groups),
        "completed": completed,
        "user_only": user_only,
        "project_ids": sorted(project_ids, key=lambda value: value or ""),
    }



def _source_text(value: Any, limit: int | None = None) -> str:
    text_value = str(value or "").strip()
    if limit is None or len(text_value) <= limit:
        return text_value
    return text_value[: limit - 1].rstrip() + "…"


async def attach_memory_source(
    db: AsyncSession,
    memory: Memory,
    source_conversation_id: str | uuid.UUID | None = None,
    source_id: str | None = None,
    context_text: str | None = None,
    source_type: str = "chat",
    source_messages: list[Message] | None = None,
    capture_status: str = "complete",
) -> dict[str, Any] | None:
    if memory is None or not getattr(memory, "id", None):
        return None

    await ensure_memory_source_schema(db)
    normalized_context = (
        ""
        if capture_status == "pending_assistant"
        else " ".join(str(context_text or "").split()).strip()
    )

    conversation_uuid = None
    raw_conversation_id = source_conversation_id or getattr(memory, "source_conversation_id", None)
    if raw_conversation_id:
        try:
            conversation_uuid = uuid.UUID(str(raw_conversation_id))
        except ValueError:
            conversation_uuid = None

    conversation_summary = ""
    conversation_title = ""
    rows: list[Message] = []
    if conversation_uuid:
        conversation_result = await db.execute(select(Conversation).where(Conversation.id == conversation_uuid))
        conversation = conversation_result.scalar_one_or_none()
        if conversation:
            conversation_summary = _source_text(conversation.summary or "")
            conversation_title = _source_text(conversation.title or "")
    if source_messages is not None:
        rows = [
            msg for msg in source_messages
            if msg.role in {"user", "assistant"} and (msg.content or "").strip()
        ]
    elif conversation_uuid:
        result = await db.execute(
            select(Message)
            .where(Message.conversation_id == conversation_uuid)
            .where(Message.role.in_(["user", "assistant"]))
            .order_by(Message.created_at.asc(), case((Message.role == "user", 0), else_=1), Message.id.asc())
        )
        rows = [msg for msg in result.scalars().all() if (msg.content or "").strip()]
    if rows and normalized_context:
        positioned_rows = []
        found_position = False
        for msg in rows:
            msg_text = " ".join((msg.content or "").split()).strip()
            pos = normalized_context.find(msg_text) if msg_text else -1
            if pos >= 0:
                found_position = True
            positioned_rows.append((
                str(msg.created_at or ""),
                pos if pos >= 0 else 10**12,
                0 if msg.role == "user" else 1,
                str(msg.id),
                msg,
            ))
        if found_position:
            rows = [item[-1] for item in sorted(positioned_rows, key=lambda item: item[:-1])]

    anchor_index = None
    if rows and source_id:
        for idx, msg in enumerate(rows):
            if str(msg.id) == str(source_id):
                anchor_index = idx
                break

    if rows and anchor_index is None and normalized_context:
        for idx in range(len(rows) - 1, -1, -1):
            msg_text = " ".join((rows[idx].content or "").split()).strip()
            if msg_text and (msg_text in normalized_context or normalized_context in msg_text):
                anchor_index = idx
                break

    if rows and anchor_index is None:
        for idx in range(len(rows) - 1, -1, -1):
            if rows[idx].role == "user":
                anchor_index = idx
                break
        if anchor_index is None:
            anchor_index = len(rows) - 1

    quote = ""
    context_before = ""
    context_after = ""
    source_message_ids: list[str] = []
    anchor_message_id = None
    if rows and anchor_index is not None:
        anchor_message_id = str(rows[anchor_index].id)
        if source_messages is not None:
            start = 0
            end = len(rows)
        else:
            user_turn_indices = [
                idx for idx, msg in enumerate(rows[: anchor_index + 1])
                if msg.role == "user"
            ]
            selected_turns = user_turn_indices[-4:]
            start = selected_turns[0] if selected_turns else max(0, anchor_index - 6)
            end = anchor_index + 1
            if capture_status != "pending_assistant":
                for idx in range(anchor_index + 1, len(rows)):
                    if rows[idx].role == "user":
                        break
                    end = idx + 1
        window = rows[start:end]
        source_message_ids = [str(msg.id) for msg in window]
        quote = _source_text(rows[anchor_index].content)
        context_before = _source_text("\n".join(f"{msg.role}: {msg.content}" for msg in rows[start:anchor_index]))
        context_after = _source_text("\n".join(f"{msg.role}: {msg.content}" for msg in rows[anchor_index + 1:end]))
    stored_context = _source_text(
        normalized_context or "\n".join(part for part in [context_before, quote, context_after] if part),
    )
    if not stored_context and not quote:
        return None

    row_id = uuid.uuid4()
    await db.execute(
        text("""
            INSERT INTO memory_sources (
                id, memory_id, conversation_id, source_message_ids, source_type,
                quote, context_before, context_after, context_text,
                conversation_title, conversation_summary,
                anchor_message_id, capture_status
            )
            VALUES (
                CAST(:id AS uuid), CAST(:memory_id AS uuid), CAST(:conversation_id AS uuid),
                CAST(:source_message_ids AS jsonb), :source_type,
                :quote, :context_before, :context_after, :context_text,
                :conversation_title, :conversation_summary,
                CAST(:anchor_message_id AS uuid), :capture_status
            )
        """),
        {
            "id": str(row_id),
            "memory_id": str(memory.id),
            "conversation_id": str(conversation_uuid) if conversation_uuid else None,
            "source_message_ids": json.dumps(source_message_ids, ensure_ascii=False),
            "source_type": source_type or "chat",
            "quote": quote,
            "context_before": context_before,
            "context_after": context_after,
            "context_text": stored_context,
            "conversation_title": conversation_title,
            "conversation_summary": conversation_summary,
            "anchor_message_id": anchor_message_id,
            "capture_status": capture_status,
        },
    )
    if capture_status == "complete":
        embed_text = (stored_context or quote or "").strip()
        if embed_text:
            try:
                emb, emb_model = await get_embedding_and_model(embed_text)
                if emb is not None:
                    vec_str = "[" + ",".join(str(x) for x in emb) + "]"
                    await db.execute(
                        text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
                        {"vec": vec_str, "model": emb_model, "sid": str(row_id)},
                    )
            except Exception:
                pass

    return {
        "source_id": str(row_id),
        "memory_id": str(memory.id),
        "conversation_id": str(conversation_uuid) if conversation_uuid else None,
        "source_message_ids": source_message_ids,
        "source_type": source_type or "chat",
        "quote": quote,
        "context_before": context_before,
        "context_after": context_after,
        "context_text": stored_context,
        "conversation_title": conversation_title,
        "conversation_summary": conversation_summary,
        "anchor_message_id": anchor_message_id,
        "capture_status": capture_status,
    }


async def recall_memory_sources(
    db: AsyncSession,
    memory_id: str | None = None,
    source_id: str | None = None,
    query: str | None = None,
    project_id: str | None = None,
    limit: int = 3,
    detail: bool = False,
) -> dict[str, Any]:
    await ensure_memory_source_schema(db)

    safe_limit = max(1, min(int(limit or 3), 8))
    target_memory_ids: list[str] = []
    skip_touch = False
    if memory_id:
        try:
            target_memory_ids = [str(uuid.UUID(str(memory_id)))]
        except ValueError:
            return {"ok": False, "reason": "invalid_memory_id", "count": 0, "items": []}
    elif query and str(query).strip():
        search_result = await search_memories(
            db=db,
            query=str(query).strip(),
            project_id=project_id,
            limit=safe_limit,
            mode="tool",
        )
        target_memory_ids = [str(memory.id) for memory in search_result.memories]
        skip_touch = True

    direct_source_ids: list[str] = []
    if query and str(query).strip() and not source_id and not memory_id:
        cleaned_query = str(query).strip()
        ds_candidate_limit = max(safe_limit * 3, 10)
        embedding, emb_model = await get_embedding_and_model(cleaned_query)
        if embedding is not None:
            vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
            vec_result = await db.execute(
                text("""
                    SELECT ms.id
                    FROM memory_sources ms
                    WHERE ms.embedding IS NOT NULL
                      AND ms.embedding_model = :emb_model
                      AND ms.capture_status = 'complete'
                      AND (ms.embedding <=> CAST(:vec AS vector)) < 0.55
                    ORDER BY ms.embedding <=> CAST(:vec AS vector)
                    LIMIT :ds_limit
                """),
                {"vec": vec_str, "emb_model": emb_model, "ds_limit": ds_candidate_limit},
            )
            direct_source_ids.extend(str(r._mapping["id"]) for r in vec_result.fetchall())
        tokens = [
            t.strip() for t in cleaned_query.replace("。", " ").replace("，", " ")
            .replace("、", " ").replace("：", " ").replace(":", " ").split()
            if len(t.strip()) >= 2
        ]
        if tokens:
            kw_params: dict[str, Any] = {"ds_limit": ds_candidate_limit}
            kw_clauses = []
            for ki, token in enumerate(tokens[:6]):
                kk = f"src_kw{ki}"
                kw_params[kk] = f"%{token}%"
                kw_clauses.append(f"(ms.context_text ILIKE :{kk} OR ms.quote ILIKE :{kk} OR ms.conversation_summary ILIKE :{kk})")
            kw_result = await db.execute(
                text(f"""
                    SELECT ms.id FROM memory_sources ms
                    WHERE ms.capture_status = 'complete' AND ({" OR ".join(kw_clauses)})
                    ORDER BY ms.created_at DESC
                    LIMIT :ds_limit
                """),
                kw_params,
            )
            for r in kw_result.fetchall():
                sid = str(r._mapping["id"])
                if sid not in direct_source_ids:
                    direct_source_ids.append(sid)

    params: dict[str, Any] = {"limit": safe_limit}
    where_parts: list[str] = []
    if source_id:
        try:
            params["source_id"] = str(uuid.UUID(str(source_id)))
            where_parts.append("ms.id = CAST(:source_id AS uuid)")
        except ValueError:
            return {"ok": False, "reason": "invalid_source_id", "count": 0, "items": []}
    elif target_memory_ids or direct_source_ids:
        predicates = []
        if target_memory_ids:
            placeholders = []
            for idx, mid in enumerate(target_memory_ids):
                key = f"memory_id_{idx}"
                params[key] = mid
                placeholders.append(f"CAST(:{key} AS uuid)")
            predicates.append(
                f"(ms.memory_id IN ({', '.join(placeholders)}) "
                f"OR ms.derived_from_memory_id IN ({', '.join(placeholders)}))"
            )
        if direct_source_ids:
            ds_placeholders = []
            for idx, sid in enumerate(direct_source_ids):
                key = f"ds_id_{idx}"
                params[key] = sid
                ds_placeholders.append(f"CAST(:{key} AS uuid)")
            predicates.append(f"ms.id IN ({', '.join(ds_placeholders)})")
        where_parts.append(f"({' OR '.join(predicates)})")
    else:
        return {"ok": True, "reason": "no_sources", "count": 0, "items": []}

    if project_id:
        try:
            params["project_id"] = str(uuid.UUID(str(project_id)))
            where_parts.append("m.project_id = CAST(:project_id AS uuid)")
        except ValueError:
            return {"ok": False, "reason": "invalid_project_id", "count": 0, "items": []}

    result = await db.execute(
        text(f"""
            SELECT
                ms.id AS source_id,
                ms.memory_id,
                ms.derived_from_memory_id,
                ms.derived_from_memory_content,
                ms.conversation_id,
                ms.source_message_ids,
                ms.source_type,
                ms.quote,
                ms.context_before,
                ms.context_after,
                ms.context_text,
                ms.conversation_title AS conversation_title_snapshot,
                ms.conversation_summary AS conversation_summary,
                c.title AS conversation_title,
                ms.created_at,
                m.content AS memory_content,
                m.summary AS memory_summary,
                m.category AS memory_category,
                m.source AS memory_source,
                m.tags AS memory_tags,
                m.project_id
            FROM memory_sources ms
            JOIN memories m ON m.id = ms.memory_id
            LEFT JOIN conversations c ON c.id = ms.conversation_id
            WHERE {' AND '.join(where_parts)}
            ORDER BY ms.created_at DESC
            LIMIT :limit
        """),
        params,
    )

    items: list[dict[str, Any]] = []
    touched_memory_ids: list[str] = []
    for row in result.fetchall():
        data = row._mapping
        mid = str(data["memory_id"])
        touched_memory_ids.append(mid)
        tags = data["memory_tags"] or []
        memory_is_consolidated = (
            data["memory_category"] == "consolidated"
            or data["memory_source"] == "consolidation"
            or "consolidated" in tags
            or data["derived_from_memory_id"] is not None
        )
        include_detail = bool(detail or source_id or not memory_is_consolidated)
        items.append({
            "source_id": str(data["source_id"]),
            "memory_id": mid,
            "memory_content": data["memory_content"],
            "memory_summary": data["memory_summary"],
            "derived_from_memory_id": str(data["derived_from_memory_id"]) if data["derived_from_memory_id"] else None,
            "derived_from_memory_content": data["derived_from_memory_content"],
            "project_id": str(data["project_id"]) if data["project_id"] else None,
            "conversation_id": str(data["conversation_id"]) if data["conversation_id"] else None,
            "conversation_title": data["conversation_title_snapshot"] or data["conversation_title"],
            "source_message_ids": data["source_message_ids"] or [],
            "source_type": data["source_type"],
            "quote": data["quote"],
            "context_before": data["context_before"] if include_detail else None,
            "context_after": data["context_after"] if include_detail else None,
            "context_text": data["context_text"] if include_detail else None,
            "conversation_summary": data["conversation_summary"],
            "detail": include_detail,
            "created_at": _dt(data["created_at"]),
        })

    if not items and target_memory_ids and not source_id:
        legacy_result = await db.execute(
            text(f"""
                SELECT
                    m.id AS memory_id,
                    m.content AS memory_content,
                    m.summary AS memory_summary,
                    m.project_id,
                    m.source_conversation_id AS conversation_id,
                    m.created_at,
                    c.title AS conversation_title,
                    c.summary AS conversation_summary
                FROM memories m
                LEFT JOIN conversations c ON c.id = CAST(m.source_conversation_id AS uuid)
                WHERE m.id IN ({', '.join(placeholders)})
                {"AND m.project_id = CAST(:project_id AS uuid)" if project_id else ""}
                ORDER BY m.created_at DESC
                LIMIT :limit
            """),
            params,
        )
        for row in legacy_result.fetchall():
            data = row._mapping
            conversation_id = data["conversation_id"]
            source_message_ids: list[str] = []
            context_text = ""
            if conversation_id:
                msg_result = await db.execute(
                    select(Message)
                    .where(Message.conversation_id == conversation_id)
                    .order_by(Message.created_at.desc(), Message.id.desc())
                    .limit(12)
                )
                legacy_messages = list(reversed(msg_result.scalars().all()))
                source_message_ids = [str(msg.id) for msg in legacy_messages]
                context_text = _source_text("\n".join(f"{msg.role}: {msg.content}" for msg in legacy_messages))
            mid = str(data["memory_id"])
            touched_memory_ids.append(mid)
            items.append({
                "source_id": None,
                "memory_id": mid,
                "memory_content": data["memory_content"],
                "memory_summary": data["memory_summary"],
                "derived_from_memory_id": None,
                "derived_from_memory_content": None,
                "project_id": str(data["project_id"]) if data["project_id"] else None,
                "conversation_id": str(conversation_id) if conversation_id else None,
                "conversation_title": data["conversation_title"],
                "source_message_ids": source_message_ids,
                "source_type": "legacy_memory",
                "quote": data["memory_content"],
                "context_before": None,
                "context_after": None,
                "context_text": context_text,
                "conversation_summary": data["conversation_summary"],
                "detail": True,
                "created_at": _dt(data["created_at"]),
            })

    unique_touched = sorted(set(touched_memory_ids))
    if unique_touched and not skip_touch:
        from app.utils.memory_inject import _load_memories_by_ids, _touch_injected_memories
        loaded = await _load_memories_by_ids(db, unique_touched)
        await _touch_injected_memories(db, list(loaded.values()))

    return {
        "ok": True,
        "reason": "recalled" if items else "no_sources",
        "mode": "detail" if detail or source_id else "auto",
        "count": len(items),
        "returned_count": len(items),
        "memory_id": memory_id,
        "source_id": source_id,
        "query": query,
        "items": items,
    }


async def inherit_memory_sources(
    db: AsyncSession,
    new_memory: Memory,
    source_memories: list[Memory],
    source_type: str = "consolidation",
) -> int:
    if new_memory is None or not getattr(new_memory, "id", None) or not source_memories:
        return 0

    await ensure_memory_source_schema(db)
    copied = 0
    for source_memory in source_memories:
        if not getattr(source_memory, "id", None):
            continue

        source_rows = await db.execute(
            text("""
                SELECT
                    conversation_id, source_message_ids, quote, context_before,
                    context_after, context_text, conversation_title, conversation_summary,
                    anchor_message_id, assistant_message_id,
                    capture_status, capture_error
                FROM memory_sources
                WHERE memory_id = CAST(:source_memory_id AS uuid)
            """),
            {"source_memory_id": str(source_memory.id)},
        )
        inherited_rows = source_rows.fetchall()
        for source_row in inherited_rows:
            data = source_row._mapping
            await db.execute(
                text("""
                    INSERT INTO memory_sources (
                        id, memory_id, derived_from_memory_id, derived_from_memory_content,
                        conversation_id, source_message_ids, source_type,
                        quote, context_before, context_after, context_text,
                        conversation_title, conversation_summary,
                        anchor_message_id, assistant_message_id, capture_status, capture_error
                    )
                    VALUES (
                        CAST(:id AS uuid), CAST(:new_memory_id AS uuid),
                        CAST(:derived_from_memory_id AS uuid), :derived_from_memory_content,
                        CAST(:conversation_id AS uuid), CAST(:source_message_ids AS jsonb), :source_type,
                        :quote, :context_before, :context_after, :context_text,
                        :conversation_title, :conversation_summary,
                        CAST(:anchor_message_id AS uuid), CAST(:assistant_message_id AS uuid),
                        :capture_status, :capture_error
                    )
                """),
                {
                    "id": str(uuid.uuid4()),
                    "new_memory_id": str(new_memory.id),
                    "derived_from_memory_id": str(source_memory.id),
                    "derived_from_memory_content": source_memory.content or "",
                    "conversation_id": str(data["conversation_id"]) if data["conversation_id"] else None,
                    "source_message_ids": json.dumps(data["source_message_ids"] or [], ensure_ascii=False),
                    "source_type": source_type,
                    "quote": data["quote"] or "",
                    "context_before": data["context_before"] or "",
                    "context_after": data["context_after"] or "",
                    "context_text": data["context_text"] or "",
                    "conversation_title": data["conversation_title"] or "",
                    "conversation_summary": data["conversation_summary"] or "",
                    "anchor_message_id": str(data["anchor_message_id"]) if data["anchor_message_id"] else None,
                    "assistant_message_id": str(data["assistant_message_id"]) if data["assistant_message_id"] else None,
                    "capture_status": data["capture_status"] or "complete",
                    "capture_error": data["capture_error"] or "",
                },
            )
            copied += 1
        if inherited_rows:
            continue

        conversation_summary = ""
        conversation_title = ""
        conversation_id = getattr(source_memory, "source_conversation_id", None)
        if conversation_id:
            conv_result = await db.execute(select(Conversation).where(Conversation.id == conversation_id))
            conversation = conv_result.scalar_one_or_none()
            if conversation:
                conversation_summary = _source_text(conversation.summary or "")
                conversation_title = _source_text(conversation.title or "")

        await db.execute(
            text("""
                INSERT INTO memory_sources (
                    id, memory_id, derived_from_memory_id, derived_from_memory_content,
                    conversation_id, source_message_ids, source_type,
                    quote, context_before, context_after, context_text,
                    conversation_title, conversation_summary
                )
                VALUES (
                    CAST(:id AS uuid), CAST(:new_memory_id AS uuid),
                    CAST(:derived_from_memory_id AS uuid), :derived_from_memory_content,
                    CAST(:conversation_id AS uuid), CAST('[]' AS jsonb), :source_type,
                    :quote, '', '', '', :conversation_title, :conversation_summary
                )
            """),
            {
                "id": str(uuid.uuid4()),
                "new_memory_id": str(new_memory.id),
                "derived_from_memory_id": str(source_memory.id),
                "derived_from_memory_content": source_memory.content or "",
                "conversation_id": str(conversation_id) if conversation_id else None,
                "source_type": f"{source_type}_memory_snapshot",
                "quote": source_memory.content or "",
                "conversation_title": conversation_title,
                "conversation_summary": conversation_summary,
            },
        )
        copied += 1

    return copied


@dataclass
class MemoryGatewaySearchResult:
    query: str
    project_id: str | None
    mode: str
    memories: list[Memory]
    prompt: str
    items: list[dict[str, Any]]
    needs_memory: bool
    needs_project_memory: bool

    @property
    def count(self) -> int:
        return len(self.memories)


def escape_like(token: str) -> str:
    """Escape LIKE/ILIKE wildcards so user text is matched literally.
    Use together with ilike(..., escape="\\\\")."""
    return (token or "").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


HYBRID_MEMORY_CANDIDATE_FACTOR = 6
HYBRID_MEMORY_MIN_CANDIDATES = 24
HYBRID_MEMORY_KEYWORD_TOKEN_LIMIT = 8
HYBRID_MEMORY_RELEVANCE_TIE_EPSILON = 0.025
HYBRID_MEMORY_STOP_TOKENS = {
    "我", "你", "用户", "助手", "sora", "Sora",
    "记忆", "之前", "以前", "上次", "还记得", "知道",
    "关于", "有关", "这个", "那个", "一下", "帮我",
}
HYBRID_MEMORY_WEAK_TOKENS = {
    "设定", "项目", "角色", "人设", "世界观", "剧情",
    "背景", "关系", "偏好", "习惯", "状态", "心情",
}


def _memory_keyword_tokens(query: str, stop_tokens: set[str] | None = None) -> list[str]:
    cleaned = (query or "").strip()
    if not cleaned:
        return []

    stop_tokens = {token.lower() for token in (stop_tokens or set()) if token}

    # 注意：这里必须是真正的转义字符（\t \r \n \\ \"），不能写成双反斜杠，
    # 否则字母 t/r/n 会被当成分隔符，把英文关键词切碎
    separators = " \t\r\n,，.。;；:：!！?？、/\\|()（）[]【】{}《》\"'“”‘’"
    normalized = cleaned
    for sep in separators:
        normalized = normalized.replace(sep, " ")

    tokens: list[str] = []
    full = " ".join(cleaned.split()).strip()
    if len(full) >= 2 and full.lower() not in stop_tokens:
        tokens.append(full)

    for token in normalized.split():
        token = token.strip()
        ascii_short_token = token.isascii() and len(token) < 3
        if len(token) >= 2 and not ascii_short_token and token.lower() not in stop_tokens and token not in tokens:
            tokens.append(token)
        if len(tokens) >= HYBRID_MEMORY_KEYWORD_TOKEN_LIMIT:
            break

    return tokens[:HYBRID_MEMORY_KEYWORD_TOKEN_LIMIT]


def _memory_keyword_score(memory: Memory, query: str, tokens: list[str], stop_tokens: set[str] | None = None) -> tuple[float, list[str], int]:
    content = memory.content or ""
    summary = memory.summary or ""
    category = memory.category or ""
    tags_text = " ".join(str(tag) for tag in (memory.tags or []))
    haystack = "\n".join([content, summary, category, tags_text]).lower()
    stop_tokens = {token.lower() for token in (stop_tokens or set()) if token}
    full_query = " ".join((query or "").split()).strip().lower()
    score_full_query = bool(full_query and full_query not in stop_tokens)

    raw_score = 0
    matched: list[str] = []

    if score_full_query and full_query in haystack:
        raw_score += 70
        matched.append(full_query)

    for token in tokens:
        needle = token.lower()
        if not needle or needle == full_query:
            continue
        if needle in haystack:
            raw_score += 8 if needle in HYBRID_MEMORY_WEAK_TOKENS else 25
            matched.append(token)

    if score_full_query and full_query in (memory.summary or "").lower():
        raw_score += 20
    if score_full_query and full_query in (memory.content or "").lower():
        raw_score += 15

    score = min(1.0, raw_score / 100.0)
    only_weak_tokens = bool(tokens) and all(token.lower() in HYBRID_MEMORY_WEAK_TOKENS for token in tokens)
    short_generic_query = len(full_query) <= 2 and len(tokens) <= 1
    if short_generic_query or only_weak_tokens:
        score = min(score, 0.55)
    return score, matched[:HYBRID_MEMORY_KEYWORD_TOKEN_LIMIT], raw_score


def _hybrid_relevance_score(vector_score: float, keyword_score: float) -> float:
    relevance = max(vector_score, keyword_score * 0.92)
    if vector_score > 0 and keyword_score > 0:
        relevance += 0.06
    return max(0.0, min(relevance, 1.0))


def _hybrid_memory_heat_score(memory: Memory) -> float:
    return max(0.0, min(float(memory.heat or 0.0), 1.0))


def _hybrid_memory_scope_tiebreak(memory: Memory, project_uuid: uuid.UUID | None) -> int:
    if project_uuid:
        return 1
    return 1 if memory.project_id is None else 0


def _memory_timestamp(value: datetime | None) -> float:
    if not value:
        return 0.0
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.timestamp()


def _hybrid_memory_primary_score(memory: Memory, relevance_score: float, query: str) -> float:
    emotion_boost = 0.0
    if _emotion_query(query):
        mood_score = max(0.0, min(float(memory.mood_score if memory.mood_score is not None else 0.5), 1.0))
        arousal = max(0.0, min(float(memory.arousal if memory.arousal is not None else 0.3), 1.0))
        emotion_boost = max(0.0, min(abs(mood_score - 0.5) * 0.7 + arousal * 0.3, 1.0))

    if emotion_boost <= 0:
        return relevance_score
    return relevance_score * 0.95 + emotion_boost * 0.05


def _sort_hybrid_memory_candidates(
    scored: list[tuple[Memory, dict[str, Any], float, float]],
    project_uuid: uuid.UUID | None,
) -> list[tuple[Memory, dict[str, Any], float, float]]:
    ordered = sorted(scored, key=lambda item: item[3], reverse=True)
    if len(ordered) <= 1:
        return ordered

    ranked: list[tuple[Memory, dict[str, Any], float, float]] = []
    index = 0
    while index < len(ordered):
        group_start_score = ordered[index][3]
        end = index + 1
        while end < len(ordered) and group_start_score - ordered[end][3] <= HYBRID_MEMORY_RELEVANCE_TIE_EPSILON:
            end += 1

        group = ordered[index:end]
        group.sort(
            key=lambda item: (
                _hybrid_memory_scope_tiebreak(item[0], project_uuid),
                _hybrid_memory_heat_score(item[0]),
                _memory_timestamp(item[0].created_at),
                str(item[0].id or ""),
            ),
            reverse=True,
        )
        ranked.extend(group)
        index = end

    return ranked


async def _search_memories_hybrid(
    db: AsyncSession,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
) -> tuple[list[Memory], list[dict[str, Any]], str]:
    cleaned = (query or "").strip()
    if not cleaned:
        return [], [], "hybrid_memory_empty_query"

    safe_limit = max(1, min(limit, 10))
    candidate_limit = max(safe_limit * HYBRID_MEMORY_CANDIDATE_FACTOR, HYBRID_MEMORY_MIN_CANDIDATES)
    needs_memory = query_likely_needs_memory(cleaned)
    needs_project_memory = query_likely_needs_project_memory(cleaned)
    max_distance = 0.58 if needs_memory else 0.50
    project_penalty = 0.0 if needs_project_memory else 0.06

    project_uuid = None
    if project_id:
        try:
            project_uuid = uuid.UUID(str(project_id))
        except ValueError:
            return [], [], "hybrid_memory_invalid_project_id"

    candidates: dict[uuid.UUID, dict[str, Any]] = {}

    embedding, embedding_model = await get_embedding_and_model(cleaned)
    if embedding is not None:
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        if project_uuid:
            sql = text("""
                SELECT id, embedding <=> CAST(:vec AS vector) AS distance
                FROM memories
                WHERE project_id = :pid
                  AND embedding IS NOT NULL
                  AND embedding_model = :embedding_model
                  AND (embedding <=> CAST(:vec AS vector)) <= :max_distance
                ORDER BY embedding <=> CAST(:vec AS vector)
                LIMIT :candidate_limit
            """)
            params = {
                "pid": str(project_uuid),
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
        vector_ids = [row._mapping["id"] for row in rows]
        if vector_ids:
            loaded = await db.execute(select(Memory).where(Memory.id.in_(vector_ids)))
            by_id = {memory.id: memory for memory in loaded.scalars().all()}
            for row in rows:
                memory_id = row._mapping["id"]
                memory = by_id.get(memory_id)
                if not memory:
                    continue
                distance = float(row._mapping["distance"])
                candidates[memory.id] = {
                    "memory": memory,
                    "distance": distance,
                    "vector_score": max(0.0, min(1.0 - distance, 1.0)),
                    "keyword_score": 0.0,
                    "keyword_raw_score": 0,
                    "matched_tokens": [],
                }

    settings_result = await db.execute(
        select(AppSetting).where(AppSetting.key.in_(["profile_user_name", "profile_assistant_name"]))
    )
    profile_stop_tokens = {
        (setting.value or "").strip()
        for setting in settings_result.scalars().all()
        if (setting.value or "").strip()
    }
    stop_tokens = HYBRID_MEMORY_STOP_TOKENS | profile_stop_tokens
    tokens = _memory_keyword_tokens(cleaned, stop_tokens=stop_tokens)
    if tokens:
        keyword_conditions = []
        for token in tokens:
            like = f"%{escape_like(token)}%"
            keyword_conditions.extend([
                Memory.content.ilike(like, escape="\\"),
                Memory.summary.ilike(like, escape="\\"),
                Memory.category.ilike(like, escape="\\"),
            ])

        stmt = (
            select(Memory)
            .where(or_(*keyword_conditions))
            .order_by(Memory.updated_at.desc(), Memory.created_at.desc())
            .limit(candidate_limit)
        )
        if project_uuid:
            stmt = stmt.where(Memory.project_id == project_uuid)

        keyword_result = await db.execute(stmt)
        for memory in keyword_result.scalars().all():
            keyword_score, matched_tokens, raw_score = _memory_keyword_score(memory, cleaned, tokens, stop_tokens=stop_tokens)
            if keyword_score <= 0:
                continue
            # 与向量通道的 project_penalty 对齐：日常搜索里，项目记忆的关键词
            # 命中也要降权，除非查询带有明确的项目线索词。
            if not project_uuid and memory.project_id is not None and not needs_project_memory:
                keyword_score *= 0.88
            entry = candidates.setdefault(memory.id, {
                "memory": memory,
                "distance": None,
                "vector_score": 0.0,
                "keyword_score": 0.0,
                "keyword_raw_score": 0,
                "matched_tokens": [],
            })
            entry["keyword_score"] = max(float(entry.get("keyword_score") or 0.0), keyword_score)
            entry["keyword_raw_score"] = max(int(entry.get("keyword_raw_score") or 0), raw_score)
            entry["matched_tokens"] = sorted(set((entry.get("matched_tokens") or []) + matched_tokens))

    scored = []
    for entry in candidates.values():
        memory = entry["memory"]
        vector_score = float(entry.get("vector_score") or 0.0)
        keyword_score = float(entry.get("keyword_score") or 0.0)
        relevance_score = _hybrid_relevance_score(vector_score, keyword_score)
        if relevance_score <= 0:
            continue
        final_score = _hybrid_memory_primary_score(memory, relevance_score, cleaned)
        scored.append((memory, entry, relevance_score, final_score))

    scored = _sort_hybrid_memory_candidates(scored, project_uuid)
    selected = scored[:safe_limit]
    memories = [item[0] for item in selected]
    await _touch_injected_memories(db, memories)

    items = []
    for memory, entry, relevance_score, final_score in selected:
        vector_score = float(entry.get("vector_score") or 0.0)
        keyword_score = float(entry.get("keyword_score") or 0.0)
        if vector_score > 0 and keyword_score > 0:
            match_type = "hybrid"
        elif keyword_score > 0:
            match_type = "keyword"
        else:
            match_type = "vector"

        item = memory_to_tool_item(memory)
        item.update({
            "match_type": match_type,
            "distance": entry.get("distance"),
            "vector_score": vector_score,
            "keyword_score": keyword_score,
            "keyword_raw_score": int(entry.get("keyword_raw_score") or 0),
            "matched_tokens": entry.get("matched_tokens") or [],
            "relevance_score": relevance_score,
            "score": final_score,
            "heat_tiebreak_score": _hybrid_memory_heat_score(memory),
            "relevance_tie_epsilon": HYBRID_MEMORY_RELEVANCE_TIE_EPSILON,
        })
        items.append(item)

    return memories, items, "hybrid_memory_search"


async def search_memories(
    db: AsyncSession,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
    mode: str = "auto",
) -> MemoryGatewaySearchResult:
    if mode == "prefetch":
        memories = []
        items = []
        result_mode = "prefetch_disabled"
    else:
        memories, items, result_mode = await _search_memories_hybrid(
            db=db,
            query=query,
            project_id=project_id,
            limit=limit,
        )

    return MemoryGatewaySearchResult(
        query=query,
        project_id=project_id,
        mode=result_mode,
        memories=memories,
        prompt=format_memories_for_prompt(memories),
        items=items,
        needs_memory=query_likely_needs_memory(query),
        needs_project_memory=query_likely_needs_project_memory(query),
    )


async def prefetch_memory_context(
    db: AsyncSession,
    query: str,
    project_id: str | None = None,
    limit: int = 5,
) -> str:
    result = await search_memories(
        db=db,
        query=query,
        project_id=project_id,
        limit=limit,
        mode="prefetch",
    )
    return result.prompt

ALLOWED_EXPLICIT_MEMORY_SOURCES = {"manual", "chat", "diary", "reading", "writing", "moment"}


def normalize_explicit_memory_source(value: str | None) -> str:
    source = (value or "manual").strip().lower()
    if source not in ALLOWED_EXPLICIT_MEMORY_SOURCES:
        raise ValueError("Invalid memory source")
    return source


def _clamp_float(value: float | int | None, default: float = 0.5) -> float:
    try:
        number = float(default if value is None else value)
    except Exception:
        number = default
    return max(0.0, min(number, 1.0))


@dataclass
class ExplicitMemoryWriteResult:
    memory: Memory
    item: dict[str, Any]
    project_name: str | None


class MemoryUpdateNotFound(LookupError):
    pass


@dataclass
class MemoryUpdateResult:
    memory: Memory
    item: dict[str, Any]


class ConversationSummaryNotFound(LookupError):
    pass


@dataclass
class ConversationSummarySaveResult:
    conversation: Conversation
    item: dict[str, Any]


def _normalize_conversation_summary_text(
    text: str,
    user_display_name: str,
    assistant_display_name: str,
) -> str:
    return (text or "").strip()


async def _conversation_summary_names(db: AsyncSession) -> tuple[str, str]:
    result = await db.execute(
        select(AppSetting).where(
            AppSetting.key.in_(["profile_user_name", "profile_assistant_name"])
        )
    )
    values = {row.key: row.value for row in result.scalars().all()}
    user_display_name = (values.get("profile_user_name") or "对方").strip() or "对方"
    assistant_display_name = (values.get("profile_assistant_name") or "Sora").strip() or "Sora"
    return user_display_name, assistant_display_name


async def generate_conversation_summary(
    db: AsyncSession,
    conversation_id: str,
    max_messages: int = 120,
) -> ConversationSummarySaveResult:
    try:
        conv_uuid = uuid.UUID(str(conversation_id))
    except ValueError:
        raise ValueError("invalid_conversation_id")

    conv_result = await db.execute(select(Conversation).where(Conversation.id == conv_uuid))
    conv = conv_result.scalar_one_or_none()
    if not conv:
        raise ConversationSummaryNotFound("conversation_not_found")

    result = await db.execute(
        select(Message)
        .where(Message.conversation_id == conv_uuid)
        .order_by(Message.created_at.asc(), case((Message.role == "user", 0), else_=1), Message.id.asc())
    )
    raw_messages = result.scalars().all()
    visible_messages: list[Message] = []
    for message in raw_messages:
        meta = message.meta if isinstance(message.meta, dict) else {}
        if meta.get("hidden") or meta.get("tool_transcript"):
            continue
        if message.role not in {"user", "assistant"}:
            continue
        content = (message.content or "").strip()
        if not content:
            continue
        visible_messages.append(message)

    if not visible_messages:
        raise ValueError("no_messages_to_summarize")

    if max_messages > 0 and len(visible_messages) > max_messages:
        visible_messages = visible_messages[-max_messages:]

    user_display_name, assistant_display_name = await _conversation_summary_names(db)
    dialogue = "\n".join(f"{message.role}: {message.content}" for message in visible_messages)
    prompt = f"""请为下面这个会话生成一段用于跨窗口衔接的摘要。

要求：
1. 用中文。
2. 200 到 500 个中文字。
3. 全文必须使用“{user_display_name}”指代对方；不要用“用户”指代对方。
4. 不要流水账，要总结这个窗口主要聊了什么、{user_display_name}当前关注点、下个窗口需要接上的上下文。
5. 不要编造对话里没有的信息。
6. 只输出摘要正文，不要标题，不要解释。

对话：
{dialogue}
"""

    summary = await memory_completion(
        db,
        [{"role": "user", "content": prompt}],
        max_tokens=800,
    )
    cleaned = _normalize_conversation_summary_text(
        summary,
        user_display_name=user_display_name,
        assistant_display_name=assistant_display_name,
    )
    if not cleaned:
        raise ValueError("empty_summary")

    previous_summary = conv.summary
    conv.summary = cleaned
    conv.updated_at = datetime.now(timezone.utc)
    await db.flush()

    return ConversationSummarySaveResult(
        conversation=conv,
        item={
            "conversation_id": str(conv.id),
            "title": conv.title,
            "project_id": str(conv.project_id) if conv.project_id else None,
            "summary": conv.summary,
            "previous_summary": previous_summary,
        },
    )


async def save_conversation_summary(
    db: AsyncSession,
    conversation_id: str,
    summary: str,
) -> ConversationSummarySaveResult:
    cleaned = (summary or "").strip()
    if not cleaned:
        raise ValueError("empty_summary")

    try:
        conv_uuid = uuid.UUID(str(conversation_id))
    except ValueError:
        raise ValueError("invalid_conversation_id")

    result = await db.execute(select(Conversation).where(Conversation.id == conv_uuid))
    conv = result.scalar_one_or_none()
    if not conv:
        raise ConversationSummaryNotFound("conversation_not_found")

    previous_summary = conv.summary
    conv.summary = cleaned
    conv.updated_at = datetime.now(timezone.utc)
    await db.flush()

    return ConversationSummarySaveResult(
        conversation=conv,
        item={
            "conversation_id": str(conv.id),
            "title": conv.title,
            "project_id": str(conv.project_id) if conv.project_id else None,
            "summary": conv.summary,
            "previous_summary": previous_summary,
        },
    )


async def update_existing_memory(
    db: AsyncSession,
    memory_id: str,
    content: str | None = None,
    category: str | None = None,
    tags: list[str] | None = None,
) -> MemoryUpdateResult:
    try:
        memory_uuid = uuid.UUID(str(memory_id))
    except ValueError:
        raise ValueError("Invalid memory id")

    result = await db.execute(select(Memory).where(Memory.id == memory_uuid))
    memory = result.scalar_one_or_none()
    if not memory:
        raise MemoryUpdateNotFound("Memory not found")

    if content is not None:
        cleaned = content.strip()
        if not cleaned:
            raise ValueError("content is empty")
        if cleaned != (memory.content or ""):
            embedding, embedding_model = await get_embedding_and_model(cleaned)
            if embedding is None:
                log_memory_error("embedding_failed_on_update", {"memory_id": str(memory.id)})
            memory.content = cleaned
            memory.summary = cleaned
            memory.embedding = embedding
            memory.embedding_model = embedding_model if embedding is not None else None
            memory.content_updated_at = datetime.now(timezone.utc)

    if category is not None:
        memory.category = category

    if tags is not None:
        memory.tags = tags

    memory.updated_at = datetime.now(timezone.utc)
    await db.flush()

    return MemoryUpdateResult(
        memory=memory,
        item=memory_to_tool_item(memory),
    )


async def write_explicit_memory(
    db: AsyncSession,
    content: str,
    project_id: str | None = None,
    mood_score: float = 0.5,
    category: str | None = None,
    tags: list[str] | None = None,
    locked: bool = False,
    source: str = "manual",
    source_id: str | None = None,
    valence: float = 0.5,
    arousal: float = 0.3,
) -> ExplicitMemoryWriteResult:
    cleaned = (content or "").strip()
    if not cleaned:
        raise ValueError("content is empty")

    project_uuid = None
    project_name = None
    if project_id:
        try:
            project_uuid = uuid.UUID(str(project_id))
        except ValueError:
            raise ValueError("Invalid project id")

        project_result = await db.execute(select(Project).where(Project.id == project_uuid))
        project = project_result.scalar_one_or_none()
        if not project:
            raise LookupError("Project not found")
        project_name = project.name

    normalized_source = normalize_explicit_memory_source(source)
    embedding, embedding_model = await get_embedding_and_model(cleaned)
    if embedding is None:
        log_memory_error("embedding_failed_on_save", {"source": normalized_source, "content_preview": cleaned[:80]})

    memory = Memory(
        content=cleaned,
        summary=cleaned,
        heat=1.0,
        mood_score=_clamp_float(mood_score, 0.5),
        locked=bool(locked),
        source=normalized_source,
        source_id=source_id,
        valence=_clamp_float(valence, 0.5),
        arousal=_clamp_float(arousal, 0.3),
        category=category,
        tags=tags or [],
        project_id=project_uuid,
        embedding=embedding,
        embedding_model=embedding_model if embedding is not None else None,
    )
    db.add(memory)
    await db.flush()

    return ExplicitMemoryWriteResult(
        memory=memory,
        item=memory_to_tool_item(memory),
        project_name=project_name,
    )

ALLOWED_MEMORY_CATEGORIES = {
    "project_progress", "emotional_state", "preference", "relationship",
    "daily", "creative_canon", "system_behavior", "long_term_plan", "other",
}


async def _get_profile_user_display_name(db: AsyncSession) -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == "profile_user_name"))
    setting = result.scalar_one_or_none()
    return (setting.value if setting else "").strip()


def _enforce_profile_username_text(text: str, user_display_name: str, force_prefix: bool = False) -> str:
    cleaned = (text or "").strip()
    if force_prefix and cleaned and not cleaned.startswith(user_display_name):
        cleaned = user_display_name + cleaned.lstrip("，。:：；; ")
    return cleaned


def _looks_like_memory_metadata_output(text: str) -> bool:
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    lowered = cleaned.lower()
    metadata_tokens = ("created_at=", "updated_at=", "category=", "mood_score=", "id=")
    token_count = sum(1 for token in metadata_tokens if token in lowered)
    if token_count >= 2:
        return True
    return lowered.startswith(metadata_tokens)


def _text_overlap_duplicate(a: str, b: str) -> bool:
    a_chars = set((a or "").strip())
    b_chars = set((b or "").strip())
    if not a_chars or not b_chars:
        return False
    overlap = len(a_chars & b_chars) / max(1, min(len(a_chars), len(b_chars)))
    return overlap >= 0.72 or a in b or b in a


async def _merge_duplicate_memory_content(
    db: AsyncSession,
    old_content: str,
    new_content: str,
    user_display_name: str,
) -> str | None:
    prompt = f"""你是一个记忆去重整理器。请把旧记忆和新记忆合并成一条更准确、更简洁的记忆。

要求：
1. 新旧内容重复时，只保留一次。
2. 新内容补充了旧内容时，保留补充后的完整含义。
3. 新内容和旧内容冲突时，以新内容为准，但不要编造对话里没有的信息。
4. 删除临时措辞、流水账、重复表达。
5. 合并后 60 到 100 个中文字。
6. 必须以“{user_display_name}”指代对方；不要用“用户”指代对方。
7. 只输出合并后的正文，不要标题，不要解释。

旧记忆：
{old_content}

新记忆：
{new_content}
"""
    try:
        merged = await memory_completion(db, [{"role": "user", "content": prompt}], max_tokens=260)
    except Exception as exc:
        print(f"Gateway duplicate memory merge error: {exc}")
        return None

    merged = _enforce_profile_username_text((merged or "").strip(), user_display_name, force_prefix=False)
    if not merged or len(merged) < 12 or _looks_like_memory_metadata_output(merged):
        return None
    return merged


async def _find_duplicate_by_vector(
    db: AsyncSession,
    project_id: str | None,
    embedding: list[float],
    embedding_model: str,
    max_distance: float = 0.24,
) -> Memory | None:
    """Find the nearest same-scope memory via pgvector, covering the whole
    scope instead of only the most recent rows."""
    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    scope_clause = "project_id = :pid" if project_id else "project_id IS NULL"
    sql = text(f"""
        SELECT id, embedding <=> CAST(:vec AS vector) AS distance
        FROM memories
        WHERE {scope_clause}
          AND embedding IS NOT NULL
          AND embedding_model = :embedding_model
        ORDER BY embedding <=> CAST(:vec AS vector)
        LIMIT 1
    """)
    params: dict[str, Any] = {"vec": vec_str, "embedding_model": embedding_model}
    if project_id:
        params["pid"] = str(project_id)

    result = await db.execute(sql, params)
    row = result.fetchone()
    if not row or float(row._mapping["distance"]) > max_distance:
        return None

    loaded = await db.execute(select(Memory).where(Memory.id == row._mapping["id"]))
    return loaded.scalar_one_or_none()


async def _refresh_duplicate_memory_if_needed(
    db: AsyncSession,
    project_id: str | None,
    content: str,
    embedding,
    embedding_model: str,
    mood_score: float,
    category: str,
) -> Memory | None:
    duplicate = None

    if embedding is not None:
        duplicate = await _find_duplicate_by_vector(
            db=db,
            project_id=project_id,
            embedding=embedding,
            embedding_model=embedding_model,
        )

    if duplicate is None:
        stmt = select(Memory).order_by(Memory.created_at.desc())
        if project_id:
            stmt = stmt.where(Memory.project_id == uuid.UUID(str(project_id)))
        else:
            stmt = stmt.where(Memory.project_id == None)
        result = await db.execute(stmt)
        for memory in result.scalars().all():
            if _text_overlap_duplicate(memory.content or "", content):
                duplicate = memory
                break

    if duplicate is None:
        return None

    duplicate.heat = 1.0
    duplicate.last_active = datetime.now(timezone.utc)
    duplicate.activation_count = int(duplicate.activation_count or 0) + 1
    duplicate.mood_score = _clamp_float(mood_score, 0.5)
    duplicate.valence = duplicate.mood_score

    if category and category != "other" and duplicate.category != "consolidated":
        duplicate.category = category

    if not duplicate.locked:
        user_display_name = await _get_profile_user_display_name(db)
        if user_display_name:
            merged = await _merge_duplicate_memory_content(
                db,
                duplicate.content or "",
                content,
                user_display_name,
            )
            if merged:
                merged_embedding, merged_model = await get_embedding_and_model(merged)
                duplicate.content = merged
                duplicate.summary = merged
                duplicate.embedding = merged_embedding
                duplicate.embedding_model = merged_model if merged_embedding is not None else None
                duplicate.content_updated_at = datetime.now(timezone.utc)
                if merged_embedding is None:
                    log_memory_error("embedding_failed_on_merge", {"memory_id": str(duplicate.id)})

    await db.flush()
    return duplicate


@dataclass
class ProposedMemoryWriteResult:
    accepted: bool
    reason: str
    should_remember: bool
    content: str | None = None
    memory: Memory | None = None
    item: dict[str, Any] | None = None
    category: str | None = None
    mood_score: float = 0.5


async def save_gateway_memory(
    db: AsyncSession,
    content: str,
    context_text: str | None = None,
    project_id: str | None = None,
    source_conversation_id: str | None = None,
    source_id: str | None = None,
    mood_score: float = 0.5,
    category: str | None = None,
) -> ProposedMemoryWriteResult:
    """Save a model-selected memory candidate.

    The model decides whether a memory is worth submitting. This backend path
    only normalizes format, validates scope ids, deduplicates/merges, and writes.
    """
    user_display_name = await _get_profile_user_display_name(db)
    if not user_display_name:
        return ProposedMemoryWriteResult(
            accepted=False,
            reason="profile username is missing",
            should_remember=False,
        )

    cleaned = _enforce_profile_username_text(content or "", user_display_name, force_prefix=False)
    if not cleaned or _looks_like_memory_metadata_output(cleaned):
        return ProposedMemoryWriteResult(
            accepted=False,
            reason="invalid memory content",
            should_remember=True,
        )

    normalized_category = (category or ("creative_canon" if project_id else "daily")).strip()
    if normalized_category not in ALLOWED_MEMORY_CATEGORIES:
        normalized_category = "other"

    normalized_mood_score = _clamp_float(mood_score, 0.5)

    project_uuid = None
    if project_id:
        try:
            project_uuid = uuid.UUID(str(project_id))
        except ValueError:
            return ProposedMemoryWriteResult(
                accepted=False,
                reason="invalid project id",
                should_remember=True,
            )
        project_result = await db.execute(select(Project).where(Project.id == project_uuid))
        if not project_result.scalar_one_or_none():
            return ProposedMemoryWriteResult(
                accepted=False,
                reason="project not found",
                should_remember=True,
            )

    source_conv_uuid = None
    if source_conversation_id:
        try:
            source_conv_uuid = uuid.UUID(str(source_conversation_id))
        except ValueError:
            source_conv_uuid = None

    embedding, embedding_model = await get_embedding_and_model(cleaned)
    if embedding is None:
        log_memory_error("embedding_failed_on_save", {"source": "gateway", "content_preview": cleaned[:80]})

    duplicate = await _refresh_duplicate_memory_if_needed(
        db=db,
        project_id=str(project_uuid) if project_uuid else None,
        content=cleaned,
        embedding=embedding,
        embedding_model=embedding_model,
        mood_score=normalized_mood_score,
        category=normalized_category,
    )
    if duplicate:
        if source_conv_uuid:
            await attach_memory_source(
                db=db,
                memory=duplicate,
                source_conversation_id=source_conv_uuid,
                source_id=source_id,
                context_text=context_text,
                source_type="save_memory_dedupe_merge",
                capture_status="pending_assistant",
            )
        return ProposedMemoryWriteResult(
            accepted=True,
            reason="merged duplicate",
            should_remember=True,
            content=duplicate.content,
            memory=duplicate,
            item=memory_to_tool_item(duplicate),
            category=duplicate.category,
            mood_score=float(duplicate.mood_score or normalized_mood_score),
        )

    memory = Memory(
        content=cleaned,
        summary=cleaned,
        heat=1.0,
        mood_score=normalized_mood_score,
        source="chat",
        source_id=source_id or source_conversation_id,
        valence=normalized_mood_score,
        arousal=0.3,
        activation_count=1,
        last_active=datetime.now(timezone.utc),
        category=normalized_category,
        tags=[],
        project_id=project_uuid,
        source_conversation_id=source_conv_uuid,
        embedding=embedding,
        embedding_model=embedding_model if embedding is not None else None,
    )
    db.add(memory)
    await db.flush()
    if source_conv_uuid:
        await attach_memory_source(
            db=db,
            memory=memory,
            source_conversation_id=source_conv_uuid,
            source_id=source_id,
            context_text=context_text,
            source_type="save_memory",
            capture_status="pending_assistant",
        )

    return ProposedMemoryWriteResult(
        accepted=True,
        reason="saved",
        should_remember=True,
        content=memory.content,
        memory=memory,
        item=memory_to_tool_item(memory),
        category=memory.category,
        mood_score=float(memory.mood_score or normalized_mood_score),
    )
