from typing import Any
from datetime import datetime, time, timezone, timedelta
from zoneinfo import ZoneInfo
import uuid
import re

from mcp.server.fastmcp import FastMCP
from sqlalchemy import select, or_, func, text

from app.database import AsyncSessionLocal
from app.models.memory import Memory
from app.models.conversation import Conversation
from app.models.diary import Diary
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.models.app_setting import AppSetting
from app.models.moment import Moment, MomentComment
from app.models.book import Book, Annotation, AnnotationComment, BookChapter
from app.models.daily_signal import DailySignal
from app.utils.embedding import get_embedding, get_embedding_and_model
from app.utils.memory_inject import _touch_injected_memories
from app.services.memory_archive import sync_memory_archive_state
from app.services.memory_gateway import (
    ConversationSummaryNotFound,
    escape_like,
    generate_conversation_summary,
    recall_memory_sources,
    save_gateway_memory,
    memory_to_tool_item,
    search_memories,
)
from app.services.memory_consolidation import run_memory_post_save_tasks
from app.utils.annotation_locate import locate_annotation
from app.services.external_tools import ToolUserError, create_generated_file
from app.services.artifacts import register_artifact_first_version, add_artifact_version
from app.services.mcp_oauth import build_mcp_oauth

_oauth_bundle = build_mcp_oauth()
_oauth_provider = _oauth_bundle[0] if _oauth_bundle else None
_oauth_settings = _oauth_bundle[1] if _oauth_bundle else None

mcp = FastMCP(
    "sora-memory-gateway",
    auth_server_provider=_oauth_provider,
    auth=_oauth_settings,
)

if _oauth_provider:
    from starlette.requests import Request
    from starlette.responses import Response

    @mcp.custom_route("/login", methods=["GET"])
    async def mcp_oauth_login(request: Request) -> Response:
        return await _oauth_provider.login_page(request)

    @mcp.custom_route("/login/callback", methods=["POST"])
    async def mcp_oauth_login_callback(request: Request) -> Response:
        return await _oauth_provider.login_callback(request)


SUMMARY_STOP_TOKENS = {
    "我", "你", "用户", "助手", "sora", "Sora",
    "摘要", "总结", "对话", "会话", "窗口", "聊天",
    "之前", "以前", "上次", "最近", "一下", "帮我",
}
SUMMARY_WEAK_TOKENS = {
    "记得", "还记得", "接上", "继续", "上下文", "内容",
}


def _split_search_tokens(query: str, stop_tokens: set[str] | None = None, limit: int = 8) -> list[str]:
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
        if len(tokens) >= limit:
            break

    return tokens[:limit]




_CN_NUM_MAP = {
    "\u4e00": 1, "\u4e24": 2, "\u4e8c": 2, "\u4e09": 3, "\u56db": 4,
    "\u4e94": 5, "\u516d": 6, "\u4e03": 7, "\u516b": 8, "\u4e5d": 9, "\u5341": 10,
}


def _parse_cn_number(raw: str) -> int | None:
    raw = (raw or "").strip()
    if raw.isdigit():
        return int(raw)
    if raw in _CN_NUM_MAP:
        return _CN_NUM_MAP[raw]
    # \u652f\u6301\u300c\u5341\u4e00\u300d\u5230\u300c\u4e5d\u5341\u4e5d\u300d\u7684\u5e38\u89c1\u7ec4\u5408
    if "\u5341" in raw and 1 < len(raw) <= 3:
        head, _, tail = raw.partition("\u5341")
        tens = _CN_NUM_MAP.get(head, 1) if head else 1
        ones = _CN_NUM_MAP.get(tail, 0) if tail else 0
        if (not head or head in _CN_NUM_MAP) and (not tail or tail in _CN_NUM_MAP):
            return tens * 10 + ones
    return None


def _extract_relative_date_range(cleaned: str) -> tuple[str, str | None, str | None] | None:
    """Parse relative Chinese date words (\u4eca\u5929/\u6628\u5929/\u4e0a\u5468/\u4e0a\u4e2a\u6708/N\u5929\u524d ...) into a
    local-date range. Returns (cleaned_query, start, end) or None when no
    relative date word is present."""
    from datetime import timedelta

    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()

    def day_range(offset_days: int) -> tuple[str, str]:
        day = today - timedelta(days=offset_days)
        iso = day.isoformat()
        return iso, iso

    def week_range(weeks_back: int) -> tuple[str, str]:
        monday = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks_back)
        return monday.isoformat(), (monday + timedelta(days=6)).isoformat()

    def month_range(months_back: int) -> tuple[str, str]:
        year = today.year
        month = today.month - months_back
        while month <= 0:
            month += 12
            year -= 1
        first = today.replace(year=year, month=month, day=1)
        if month == 12:
            next_first = first.replace(year=year + 1, month=1)
        else:
            next_first = first.replace(month=month + 1)
        return first.isoformat(), (next_first - timedelta(days=1)).isoformat()

    fixed_words: list[tuple[str, tuple[str, str]]] = [
        ("\u5927\u524d\u5929", day_range(3)),
        ("\u524d\u5929", day_range(2)),
        ("\u6628\u5929", day_range(1)),
        ("\u4eca\u5929", day_range(0)),
        ("\u4e0a\u4e0a\u5468", week_range(2)),
        ("\u4e0a\u5468", week_range(1)),
        ("\u4e0a\u4e00\u5468", week_range(1)),
        ("\u8fd9\u5468", week_range(0)),
        ("\u672c\u5468", week_range(0)),
        ("\u8fd9\u4e00\u5468", week_range(0)),
        ("\u4e0a\u4e0a\u4e2a\u6708", month_range(2)),
        ("\u4e0a\u4e0a\u6708", month_range(2)),
        ("\u4e0a\u4e2a\u6708", month_range(1)),
        ("\u4e0a\u6708", month_range(1)),
        ("\u8fd9\u4e2a\u6708", month_range(0)),
        ("\u672c\u6708", month_range(0)),
    ]
    for word, (start, end) in fixed_words:
        if word in cleaned:
            stripped = re.sub(r"\s+", " ", cleaned.replace(word, " ")).strip()
            return stripped, start, end

    n_match = re.search(r"([0-9\u4e00\u4e24\u4e8c\u4e09\u56db\u4e94\u516d\u4e03\u516b\u4e5d\u5341]{1,3})\s*(\u5929|\u65e5|\u5468|\u4e2a\u6708|\u6708)\s*(\u524d|\u4e4b\u524d)", cleaned)
    if n_match:
        count = _parse_cn_number(n_match.group(1))
        unit = n_match.group(2)
        if count and count > 0:
            if unit in {"\u5929", "\u65e5"}:
                start, end = day_range(count)
            elif unit == "\u5468":
                start, end = week_range(count)
            else:
                start, end = month_range(count)
            stripped = re.sub(r"\s+", " ", cleaned.replace(n_match.group(0), " ")).strip()
            return stripped, start, end

    return None


def _extract_local_date_range_from_query(
    query: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[str, str | None, str | None]:
    cleaned = (query or "").strip()
    if start_date or end_date or not cleaned:
        return cleaned, start_date, end_date

    date_match = re.search(r"(20\d{2})[-/.\u5e74](\d{1,2})[-/.\u6708](\d{1,2})\u65e5?", cleaned)
    if date_match:
        year, month, day = date_match.groups()
        inferred_date = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        cleaned = re.sub(r"(20\d{2})[-/.\u5e74]\d{1,2}[-/.\u6708]\d{1,2}\u65e5?", " ", cleaned).strip()
        return re.sub(r"\s+", " ", cleaned).strip(), inferred_date, inferred_date

    month_day_match = re.search(r"(?<!\d)(\d{1,2})\u6708(\d{1,2})\u65e5?", cleaned)
    if month_day_match:
        month, day = month_day_match.groups()
        current_year = datetime.now(ZoneInfo("Asia/Shanghai")).year
        inferred_date = f"{current_year:04d}-{int(month):02d}-{int(day):02d}"
        cleaned = re.sub(r"(?<!\d)\d{1,2}\u6708\d{1,2}\u65e5?", " ", cleaned).strip()
        return re.sub(r"\s+", " ", cleaned).strip(), inferred_date, inferred_date

    relative = _extract_relative_date_range(cleaned)
    if relative:
        return relative

    return cleaned, start_date, end_date


def _strip_date_query_words(query: str, words: set[str]) -> str:
    cleaned = query or ""
    for word in words:
        cleaned = cleaned.replace(word, " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _strip_diary_date_query(query: str) -> str:
    cleaned = query or ""
    date_patterns = (
        r"20\d{2}\s*(?:\u5e74|[-/.])\s*\d{1,2}\s*(?:\u6708|[-/.])\s*\d{1,2}\s*(?:\u65e5|\u53f7)?",
        r"(?<!\d)\d{1,2}\s*\u6708\s*\d{1,2}\s*(?:\u65e5|\u53f7)?",
    )
    for pattern in date_patterns:
        cleaned = re.sub(pattern, " ", cleaned)
    cleaned = _strip_date_query_words(cleaned, {
        "日记", "日志", "记录", "回顾", "内容", "日期", "当天", "那天",
        "的", "号", "日", "年", "月",
    })
    cleaned = re.sub(r"[\s,，。；;：:、/\-_.]+", " ", cleaned).strip()
    return cleaned

def _local_dt(value: datetime | None) -> str | None:
    if not value:
        return None
    local_tz = ZoneInfo("Asia/Shanghai")
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(local_tz).isoformat()


def _parse_local_date_range(start_date: str | None, end_date: str | None) -> tuple[datetime | None, datetime | None, str | None]:
    if not start_date and not end_date:
        return None, None, None

    try:
        start_day = datetime.strptime(start_date or end_date or "", "%Y-%m-%d").date()
        end_day = datetime.strptime(end_date or start_date or "", "%Y-%m-%d").date()
    except ValueError:
        return None, None, "invalid_date"

    if end_day < start_day:
        return None, None, "invalid_date_range"

    local_tz = ZoneInfo("Asia/Shanghai")
    start_dt = datetime.combine(start_day, time.min, tzinfo=local_tz).astimezone(timezone.utc)
    end_dt = datetime.combine(end_day, time.max, tzinfo=local_tz).astimezone(timezone.utc)
    return start_dt, end_dt, None


def _daily_diary_window_from_dates(
    start_dt: datetime,
    end_dt: datetime,
    start_date_raw: str | None = None,
    end_date_raw: str | None = None,
) -> tuple[datetime, datetime]:
    local_tz = ZoneInfo("Asia/Shanghai")
    start_day = datetime.strptime(start_date_raw or start_dt.astimezone(local_tz).date().isoformat(), "%Y-%m-%d").date()
    end_day = datetime.strptime(end_date_raw or end_dt.astimezone(local_tz).date().isoformat(), "%Y-%m-%d").date()
    diary_start = datetime.combine(start_day, time(hour=3), tzinfo=local_tz).astimezone(timezone.utc)
    diary_end = datetime.combine(end_day + timedelta(days=1), time(hour=3), tzinfo=local_tz).astimezone(timezone.utc)
    return diary_start, diary_end


def _apply_diary_date_filter(
    stmt,
    start_dt: datetime | None,
    end_dt: datetime | None,
    entry_type: str | None = None,
    start_date_raw: str | None = None,
    end_date_raw: str | None = None,
):
    if not start_dt or not end_dt:
        return stmt

    if entry_type == "daily":
        diary_start, diary_end = _daily_diary_window_from_dates(start_dt, end_dt, start_date_raw, end_date_raw)
        return stmt.where(
            or_(
                (Diary.period_start >= diary_start) & (Diary.period_start < diary_end),
                (Diary.date >= diary_start) & (Diary.date < diary_end),
            )
        )

    return stmt.where(
        or_(
            Diary.date.between(start_dt, end_dt),
            (
                Diary.period_start <= end_dt
            ) & (
                Diary.period_end >= start_dt
            ),
        )
    )


def _summary_keyword_score(conv: Conversation, query: str, tokens: list[str], stop_tokens: set[str] | None = None) -> tuple[int, float, list[str]]:
    stop_tokens = {token.lower() for token in (stop_tokens or set()) if token}
    title = (conv.title or "").lower()
    summary = (conv.summary or "").lower()
    full = " ".join((query or "").split()).strip().lower()
    score_full = bool(full and full not in stop_tokens)

    raw_score = 0
    matched: list[str] = []

    if score_full and full in title:
        raw_score += 80
        matched.append(full)
    if score_full and full in summary:
        raw_score += 60
        matched.append(full)

    for token in tokens:
        needle = token.lower()
        if not needle or needle == full:
            continue
        weight_title = 6 if needle in SUMMARY_WEAK_TOKENS else 20
        weight_summary = 3 if needle in SUMMARY_WEAK_TOKENS else 10
        if needle in title:
            raw_score += weight_title
            matched.append(token)
        if needle in summary:
            raw_score += weight_summary
            matched.append(token)

    keyword_score = min(1.0, raw_score / 100.0)
    only_weak_tokens = bool(tokens) and all(token.lower() in SUMMARY_WEAK_TOKENS for token in tokens)
    if only_weak_tokens:
        keyword_score = min(keyword_score, 0.45)

    return raw_score, keyword_score, sorted(set(matched))


@mcp.tool()
async def search_memory(
    query: str,
    project_id: str | None = None,
    limit: int = 4,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Search Sora memories. Daily scope uses project_id=None; project scope uses a project_id."""
    cleaned, start_date, end_date = _extract_local_date_range_from_query(query, start_date, end_date)
    start_dt, end_dt, date_error = _parse_local_date_range(start_date, end_date)
    if date_error:
        return {"query": query, "project_id": project_id, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": date_error}

    async with AsyncSessionLocal() as db:
        if start_dt and end_dt:
            safe_limit = max(1, min(limit, 20))
            stmt = select(Memory).where(Memory.created_at.between(start_dt, end_dt)).order_by(Memory.created_at.desc()).limit(safe_limit)
            if project_id:
                try:
                    project_uuid = uuid.UUID(project_id)
                except ValueError:
                    return {"query": query, "project_id": project_id, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": "invalid_project_id"}
                stmt = stmt.where(Memory.project_id == project_uuid)
            cleaned_for_tokens = _strip_date_query_words(cleaned, {"记忆", "记得", "记了", "记录", "历史", "那天", "当天", "什么", "内容", "查一下", "查", "搜一下", "搜", "帮我", "我", "你"})
            tokens = _split_search_tokens(cleaned_for_tokens, limit=8)
            if tokens:
                stmt = stmt.where(or_(*[
                    or_(
                        Memory.content.ilike(f"%{escape_like(token)}%", escape="\\"),
                        Memory.summary.ilike(f"%{escape_like(token)}%", escape="\\"),
                        Memory.category.ilike(f"%{escape_like(token)}%", escape="\\"),
                    )
                    for token in tokens[:8]
                ]))
            result = await db.execute(stmt)
            memories = result.scalars().all()
            await _touch_injected_memories(db, memories)
            await db.commit()
            items = [memory_to_tool_item(memory) for memory in memories]
            return {
                "query": query,
                "cleaned_query": cleaned_for_tokens,
                "project_id": project_id,
                "mode": "date_filtered_memory_search",
                "start_date": start_date,
                "end_date": end_date,
                "count": len(items),
                "needs_memory": True,
                "needs_project_memory": bool(project_id),
                "items": items,
                "prompt": "",
            }

        result = await search_memories(
            db,
            cleaned or query,
            project_id=project_id,
            limit=limit,
            mode="tool",
        )
        await db.commit()
        return {
            "query": result.query,
            "project_id": result.project_id,
            "mode": result.mode,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(result.items),
            "needs_memory": result.needs_memory,
            "needs_project_memory": result.needs_project_memory,
            "items": result.items,
            "prompt": result.prompt,
        }


@mcp.tool()
async def memory_search(
    query: str,
    project_id: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Search Sora memories. Daily scope uses project_id=None; project scope uses a project_id."""
    async with AsyncSessionLocal() as db:
        result = await search_memories(
            db=db,
            query=query,
            project_id=project_id,
            limit=limit,
            mode="mcp",
        )
        await db.commit()
        return {
            "query": result.query,
            "project_id": result.project_id,
            "mode": result.mode,
            "count": result.count,
            "needs_memory": result.needs_memory,
            "needs_project_memory": result.needs_project_memory,
            "items": result.items,
            "prompt": result.prompt,
        }


@mcp.tool()
async def recall_memory_source(
    memory_id: str | None = None,
    source_id: str | None = None,
    query: str | None = None,
    project_id: str | None = None,
    limit: int = 3,
    detail: bool = False,
) -> dict[str, Any]:
    """Recall original chat/source context behind saved memories."""
    async with AsyncSessionLocal() as db:
        result = await recall_memory_sources(
            db=db,
            memory_id=memory_id,
            source_id=source_id,
            query=query,
            project_id=project_id,
            limit=limit,
            detail=detail,
        )
        if result.get("ok") and result.get("count", 0) > 0:
            await db.commit()
        else:
            await db.rollback()
        return result


@mcp.tool()
async def save_memory(
    content: str,
    context_text: str | None = None,
    project_id: str | None = None,
    source_conversation_id: str | None = None,
    source_id: str | None = None,
    mood_score: float = 0.5,
    category: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Save a model-selected durable Sora memory. Backend normalizes format and deduplicates; it does not re-run should_remember."""
    async with AsyncSessionLocal() as db:
        result = await save_gateway_memory(
            db=db,
            content=content,
            context_text=context_text,
            project_id=project_id,
            source_conversation_id=source_conversation_id,
            source_id=source_id,
            mood_score=mood_score,
            category=category,
        )
        if dry_run:
            await db.rollback()
        elif result.accepted:
            await db.commit()
            if result.memory is not None:
                await db.refresh(result.memory)
            # Chat saves carry a pending source row. Consolidation must wait
            # until the exact assistant response has completed that source.
            # Non-chat/direct MCP saves have no such boundary and keep the
            # original immediate post-save behavior.
            if result.reason == "saved" and not dry_run and not source_conversation_id:
                await run_memory_post_save_tasks(project_id)
                # Direct/non-chat writes keep the original immediate archive
                # sync. Chat writes run it inside the delayed post-save task
                # after their source row is complete.
                if not source_conversation_id and await sync_memory_archive_state(db):
                    await db.commit()
        else:
            await db.rollback()

        return {
            "accepted": result.accepted,
            "reason": result.reason,
            "should_remember": result.should_remember,
            "content": result.content,
            "category": result.category,
            "mood_score": result.mood_score,
            "item": result.item,
            "dry_run": dry_run,
        }

@mcp.tool()
async def summarize_conversation(
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Generate and overwrite the current conversation summary."""
    if not conversation_id:
        return {"ok": False, "reason": "missing_conversation_id", "count": 0, "returned_count": 0, "items": []}

    async with AsyncSessionLocal() as db:
        try:
            result = await generate_conversation_summary(
                db=db,
                conversation_id=conversation_id,
            )
        except ValueError as exc:
            await db.rollback()
            return {"ok": False, "reason": str(exc), "count": 0, "returned_count": 0, "items": []}
        except ConversationSummaryNotFound:
            await db.rollback()
            return {"ok": False, "reason": "conversation_not_found", "count": 0, "returned_count": 0, "items": []}
        except Exception as exc:
            await db.rollback()
            return {"ok": False, "reason": "summary_generation_failed", "error": repr(exc), "count": 0, "returned_count": 0, "items": []}

        await db.commit()
        await db.refresh(result.conversation)
        item = {
            "source": "conversation_summary",
            "id": result.item.get("conversation_id"),
            "conversation_id": result.item.get("conversation_id"),
            "title": result.item.get("title") or "Conversation summary",
            "project_id": result.item.get("project_id"),
            "content": result.item.get("summary"),
            "summary": result.item.get("summary"),
            "previous_summary": result.item.get("previous_summary"),
        }
        return {
            "ok": True,
            "reason": "summarized",
            "conversation_id": result.item.get("conversation_id"),
            "title": result.item.get("title"),
            "summary": result.item.get("summary"),
            "previous_summary": result.item.get("previous_summary"),
            "count": 1,
            "returned_count": 1,
            "items": [item],
        }


@mcp.tool()
async def search_summary(
    query: str,
    project_id: str | None = None,
    limit: int = 5,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Search existing conversation summaries."""
    cleaned, start_date, end_date = _extract_local_date_range_from_query(query, start_date, end_date)
    start_dt, end_dt, date_error = _parse_local_date_range(start_date, end_date)
    if date_error:
        return {"query": query, "project_id": project_id, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": date_error}
    safe_limit = max(1, min(limit, 20))
    candidate_limit = max(safe_limit * 8, 30)

    async with AsyncSessionLocal() as db:
        project_uuid = None
        if project_id:
            try:
                project_uuid = uuid.UUID(project_id)
            except ValueError:
                return {"query": query, "project_id": project_id, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": "invalid_project_id"}

        settings_result = await db.execute(
            select(AppSetting).where(AppSetting.key.in_(["profile_user_name", "profile_assistant_name"]))
        )
        profile_stop_tokens = {
            (setting.value or "").strip()
            for setting in settings_result.scalars().all()
            if (setting.value or "").strip()
        }
        stop_tokens = SUMMARY_STOP_TOKENS | profile_stop_tokens
        tokens = _split_search_tokens(cleaned, stop_tokens=stop_tokens)
        if start_dt and end_dt:
            cleaned = _strip_date_query_words(cleaned, {"摘要", "总结", "窗口", "对话", "会话", "聊天", "那天", "当天", "什么", "内容", "查一下", "查", "搜一下", "搜", "帮我"})
            tokens = _split_search_tokens(cleaned, stop_tokens=stop_tokens)

        candidates: dict[uuid.UUID, dict] = {}

        # --- Vector channel ---
        if cleaned:
            embedding, embedding_model = await get_embedding_and_model(cleaned)
            if embedding is not None and embedding_model:
                vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
                vec_where = [
                    "summary IS NOT NULL",
                    "TRIM(summary) != ''",
                    "embedding IS NOT NULL",
                    "embedding_model = :embedding_model",
                    "(embedding <=> CAST(:vec AS vector)) <= :max_distance",
                ]
                vec_params: dict = {
                    "vec": vec_str,
                    "embedding_model": embedding_model,
                    "max_distance": 0.55,
                    "candidate_limit": candidate_limit,
                }
                if project_uuid:
                    vec_where.append("project_id = CAST(:pid AS uuid)")
                    vec_params["pid"] = str(project_uuid)
                if start_dt and end_dt:
                    vec_where.append("created_at BETWEEN :start_dt AND :end_dt")
                    vec_params["start_dt"] = start_dt
                    vec_params["end_dt"] = end_dt
                vec_sql = text(
                    "SELECT id, embedding <=> CAST(:vec AS vector) AS distance "
                    "FROM conversations WHERE " + " AND ".join(vec_where) + " "
                    "ORDER BY embedding <=> CAST(:vec AS vector) "
                    "LIMIT :candidate_limit"
                )
                vec_result = await db.execute(vec_sql, vec_params)
                vec_ids = [row._mapping["id"] for row in vec_result.fetchall()]
                if vec_ids:
                    loaded = await db.execute(select(Conversation).where(Conversation.id.in_(vec_ids)))
                    by_id = {c.id: c for c in loaded.scalars().all()}
                    for row_id in vec_ids:
                        conv = by_id.get(row_id)
                        if conv:
                            candidates[conv.id] = {"conv": conv, "vector_score": 0.0, "keyword_score": 0.0}
                    # re-fetch distances
                    vec_result2 = await db.execute(vec_sql, vec_params)
                    for row in vec_result2.fetchall():
                        cid = row._mapping["id"]
                        if cid in candidates:
                            candidates[cid]["vector_score"] = max(0.0, 1.0 - float(row._mapping["distance"]))

        # --- Keyword channel ---
        if tokens:
            kw_stmt = (
                select(Conversation)
                .where(Conversation.summary.isnot(None))
                .where(func.trim(Conversation.summary) != "")
                .where(or_(*[
                    or_(
                        Conversation.summary.ilike(f"%{escape_like(token)}%", escape="\\"),
                        Conversation.title.ilike(f"%{escape_like(token)}%", escape="\\"),
                    )
                    for token in tokens[:8]
                ]))
                .order_by(Conversation.updated_at.desc())
                .limit(candidate_limit)
            )
            if project_uuid:
                kw_stmt = kw_stmt.where(Conversation.project_id == project_uuid)
            if start_dt and end_dt:
                kw_stmt = kw_stmt.where(Conversation.created_at.between(start_dt, end_dt))
            kw_result = await db.execute(kw_stmt)
            for conv in kw_result.scalars().all():
                raw_score, keyword_score, matched = _summary_keyword_score(conv, cleaned, tokens, stop_tokens=stop_tokens)
                if keyword_score <= 0:
                    continue
                entry = candidates.setdefault(conv.id, {"conv": conv, "vector_score": 0.0, "keyword_score": 0.0})
                entry["keyword_score"] = max(entry["keyword_score"], keyword_score)
                entry["matched_tokens"] = matched

        # --- Fallback: no candidates ---
        search_mode = "hybrid" if candidates else "recent"
        if not candidates:
            recent_stmt = (
                select(Conversation)
                .where(Conversation.summary.isnot(None))
                .where(func.trim(Conversation.summary) != "")
                .order_by(Conversation.updated_at.desc())
                .limit(safe_limit)
            )
            if project_uuid:
                recent_stmt = recent_stmt.where(Conversation.project_id == project_uuid)
            if start_dt and end_dt:
                recent_stmt = recent_stmt.where(Conversation.created_at.between(start_dt, end_dt))
            result = await db.execute(recent_stmt)
            for conv in result.scalars().all():
                candidates[conv.id] = {"conv": conv, "vector_score": 0.0, "keyword_score": 0.0}
            if tokens:
                search_mode = "recent_fallback"

        # --- Rank ---
        scored = []
        for entry in candidates.values():
            vs = entry["vector_score"]
            ks = entry["keyword_score"]
            relevance = max(vs, ks * 0.92)
            if vs > 0 and ks > 0:
                relevance += min(vs, ks) * 0.15
            entry["relevance"] = relevance
            scored.append(entry)
        scored.sort(key=lambda e: e["relevance"], reverse=True)
        top = scored[:safe_limit]

        items = []
        for entry in top:
            conv = entry["conv"]
            raw_score, keyword_score, matched_tokens = _summary_keyword_score(conv, cleaned, tokens, stop_tokens=stop_tokens)
            items.append({
                "conversation_id": str(conv.id),
                "title": conv.title,
                "project_id": str(conv.project_id) if conv.project_id else None,
                "summary": conv.summary,
                "created_at": _local_dt(conv.created_at),
                "updated_at": _local_dt(conv.updated_at),
                "score": raw_score if tokens else None,
                "keyword_score": keyword_score if tokens else None,
                "matched_tokens": matched_tokens if tokens else [],
            })

        return {
            "query": query,
            "cleaned_query": cleaned,
            "project_id": project_id,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(items),
            "items": items,
            "mode": search_mode,
        }


@mcp.tool()
async def get_diary(
    query: str | None = None,
    entry_type: str | None = None,
    limit: int = 5,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Retrieve diary entries. Use when the user asks about diary/history/reflection."""
    entry_type_aliases = {
        "day": "daily",
        "daily": "daily",
        "date": "daily",
        "diary": "daily",
        "journal": "daily",
        "日记": "daily",
        "week": "weekly",
        "weekly": "weekly",
        "周记": "weekly",
        "month": "monthly",
        "monthly": "monthly",
        "月记": "monthly",
    }
    normalized_entry_type = entry_type_aliases.get((entry_type or "").strip().lower())
    if not normalized_entry_type and start_date and end_date and start_date == end_date:
        normalized_entry_type = "daily"
    safe_limit = max(1, min(limit, 20))
    candidate_limit = max(safe_limit * 8, 30)
    cleaned = (query or "").strip()
    cleaned, start_date, end_date = _extract_local_date_range_from_query(cleaned, start_date, end_date)
    if not normalized_entry_type and start_date and end_date and start_date == end_date:
        normalized_entry_type = "daily"
    if start_date or end_date:
        cleaned = _strip_diary_date_query(cleaned)
    start_dt, end_dt, date_error = _parse_local_date_range(start_date, end_date)
    if date_error:
        return {
            "query": query,
            "entry_type": normalized_entry_type or entry_type,
            "requested_entry_type": entry_type,
            "start_date": start_date,
            "end_date": end_date,
            "count": 0,
            "items": [],
            "reason": date_error,
        }

    def diary_item(entry: Diary, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        local_tz = ZoneInfo("Asia/Shanghai")
        anchor_dt = entry.period_start or entry.date
        local_anchor = None
        if anchor_dt:
            if anchor_dt.tzinfo is None:
                anchor_dt = anchor_dt.replace(tzinfo=timezone.utc)
            local_anchor = anchor_dt.astimezone(local_tz)
        diary_date = local_anchor.date().isoformat() if local_anchor else None
        period_label = None
        if diary_date and entry.entry_type == "daily":
            period_label = f"{diary_date} 北京日记"
        elif entry.period_start and entry.period_end:
            local_start = entry.period_start.astimezone(local_tz) if entry.period_start.tzinfo else entry.period_start.replace(tzinfo=timezone.utc).astimezone(local_tz)
            local_end = entry.period_end.astimezone(local_tz) if entry.period_end.tzinfo else entry.period_end.replace(tzinfo=timezone.utc).astimezone(local_tz)
            period_label = f"{local_start.date().isoformat()} 至 {local_end.date().isoformat()}"
        item = {
            "id": str(entry.id),
            "entry_type": entry.entry_type,
            "title": entry.title,
            "content": entry.content,
            "mood": entry.mood,
            "mood_score": entry.mood_score,
            "tags": entry.tags or [],
            "period_start": entry.period_start.isoformat() if entry.period_start else None,
            "period_end": entry.period_end.isoformat() if entry.period_end else None,
            "date": entry.date.isoformat() if entry.date else None,
            "local_date": diary_date,
            "diary_date": diary_date,
            "period_label": period_label,
            "created_at": _local_dt(entry.created_at),
            "updated_at": _local_dt(entry.updated_at),
        }
        if extra:
            item.update(extra)
        return item

    async with AsyncSessionLocal() as db:
        if not cleaned:
            stmt = (
                select(Diary)
                .order_by(Diary.date.desc().nullslast(), Diary.created_at.desc())
                .limit(safe_limit)
            )
            if normalized_entry_type:
                stmt = stmt.where(Diary.entry_type == normalized_entry_type)
            stmt = _apply_diary_date_filter(stmt, start_dt, end_dt, normalized_entry_type, start_date, end_date)

            result = await db.execute(stmt)
            entries = result.scalars().all()
            return {
                "query": query,
                "entry_type": normalized_entry_type or entry_type,
                "requested_entry_type": entry_type,
                "start_date": start_date,
                "end_date": end_date,
                "mode": "recent",
                "count": len(entries),
                "items": [diary_item(entry) for entry in entries],
            }

        settings_result = await db.execute(
            select(AppSetting).where(AppSetting.key.in_(["profile_user_name", "profile_assistant_name"]))
        )
        profile_stop_tokens = {
            (setting.value or "").strip()
            for setting in settings_result.scalars().all()
            if (setting.value or "").strip()
        }
        stop_tokens = SUMMARY_STOP_TOKENS | profile_stop_tokens
        tokens = _split_search_tokens(cleaned, stop_tokens=stop_tokens)
        candidates: dict[uuid.UUID, dict[str, Any]] = {}

        embedding = await get_embedding(cleaned)
        if embedding is not None:
            vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
            where_entry_type = "AND entry_type = :entry_type" if normalized_entry_type else ""
            where_date = ""
            if start_dt and end_dt:
                if normalized_entry_type == "daily":
                    where_date = """
                      AND (
                        (period_start >= :start_dt AND period_start < :end_dt)
                        OR (date >= :start_dt AND date < :end_dt)
                      )
                    """
                else:
                    where_date = """
                      AND (
                        date BETWEEN :start_dt AND :end_dt
                        OR (period_start <= :end_dt AND period_end >= :start_dt)
                      )
                    """
            sql = text(f"""
                SELECT id, embedding <=> CAST(:vec AS vector) AS distance
                FROM diary
                WHERE embedding IS NOT NULL
                  {where_entry_type}
                  {where_date}
                  AND (embedding <=> CAST(:vec AS vector)) <= :max_distance
                ORDER BY embedding <=> CAST(:vec AS vector)
                LIMIT :candidate_limit
            """)
            params: dict[str, Any] = {
                "vec": vec_str,
                "max_distance": 0.58,
                "candidate_limit": candidate_limit,
            }
            if normalized_entry_type:
                params["entry_type"] = normalized_entry_type
            if start_dt and end_dt:
                if normalized_entry_type == "daily":
                    params["start_dt"], params["end_dt"] = _daily_diary_window_from_dates(start_dt, end_dt, start_date, end_date)
                else:
                    params["start_dt"] = start_dt
                    params["end_dt"] = end_dt

            result = await db.execute(sql, params)
            rows = result.fetchall()
            vector_ids = [row._mapping["id"] for row in rows]
            if vector_ids:
                loaded = await db.execute(select(Diary).where(Diary.id.in_(vector_ids)))
                by_id = {entry.id: entry for entry in loaded.scalars().all()}
                for row in rows:
                    entry_id = row._mapping["id"]
                    entry = by_id.get(entry_id)
                    if not entry:
                        continue
                    distance = float(row._mapping["distance"])
                    candidates[entry.id] = {
                        "entry": entry,
                        "distance": distance,
                        "vector_score": max(0.0, min(1.0 - distance, 1.0)),
                        "keyword_score": 0.0,
                        "matched_tokens": [],
                    }

        if tokens:
            conditions = []
            for token in tokens[:8]:
                like = f"%{escape_like(token)}%"
                conditions.extend([
                    Diary.title.ilike(like, escape="\\"),
                    Diary.content.ilike(like, escape="\\"),
                    Diary.mood.ilike(like, escape="\\"),
                ])

            stmt = (
                select(Diary)
                .where(or_(*conditions))
                .order_by(Diary.date.desc().nullslast(), Diary.created_at.desc())
                .limit(candidate_limit)
            )
            if normalized_entry_type:
                stmt = stmt.where(Diary.entry_type == normalized_entry_type)
            stmt = _apply_diary_date_filter(stmt, start_dt, end_dt, normalized_entry_type, start_date, end_date)

            result = await db.execute(stmt)
            for entry in result.scalars().all():
                title = (entry.title or "").lower()
                content = (entry.content or "").lower()
                mood = (entry.mood or "").lower()
                raw_score = 0
                matched = []
                full = " ".join(cleaned.split()).strip().lower()
                if full and full not in stop_tokens and full in title:
                    raw_score += 70
                    matched.append(full)
                if full and full not in stop_tokens and full in content:
                    raw_score += 55
                    matched.append(full)
                for token in tokens[:8]:
                    needle = token.lower()
                    if not needle or needle == full:
                        continue
                    if needle in title:
                        raw_score += 20
                        matched.append(token)
                    if needle in content:
                        raw_score += 10
                        matched.append(token)
                    if needle in mood:
                        raw_score += 12
                        matched.append(token)

                keyword_score = min(1.0, raw_score / 100.0)
                if keyword_score <= 0:
                    continue

                item = candidates.setdefault(entry.id, {
                    "entry": entry,
                    "distance": None,
                    "vector_score": 0.0,
                    "keyword_score": 0.0,
                    "matched_tokens": [],
                })
                item["keyword_score"] = max(float(item.get("keyword_score") or 0.0), keyword_score)
                item["matched_tokens"] = sorted(set((item.get("matched_tokens") or []) + matched))

        def recency_score(entry: Diary) -> float:
            basis = entry.date or entry.created_at or entry.updated_at
            if not basis:
                return 0.0
            age_days = max(0.0, (datetime.now(timezone.utc) - basis).total_seconds() / 86400)
            return max(0.0, min(1.0, 1.0 - age_days / 90.0))

        emotion_query = any(cue in cleaned for cue in ("心情", "情绪", "状态", "难过", "开心", "焦虑", "压力", "害怕", "喜欢", "讨厌"))
        scored = []
        for data in candidates.values():
            entry = data["entry"]
            vector_score = float(data.get("vector_score") or 0.0)
            keyword_score = float(data.get("keyword_score") or 0.0)
            relevance_score = max(vector_score, keyword_score * 0.92)
            if vector_score > 0 and keyword_score > 0:
                relevance_score = min(1.0, relevance_score + 0.06)
            if relevance_score <= 0:
                continue

            mood_boost = 0.0
            if emotion_query:
                mood_score = max(0.0, min(float(entry.mood_score if entry.mood_score is not None else 0.5), 1.0))
                mood_boost = abs(mood_score - 0.5) * 2.0
                mood_boost = max(0.0, min(mood_boost, 1.0))

            recent = recency_score(entry)
            final_score = relevance_score * 0.70 + recent * 0.25 + mood_boost * 0.05
            scored.append((entry, data, relevance_score, recent, final_score))

        scored.sort(key=lambda item: item[4], reverse=True)
        selected = scored[:safe_limit]

        items = []
        for entry, data, relevance_score, recent, final_score in selected:
            vector_score = float(data.get("vector_score") or 0.0)
            keyword_score = float(data.get("keyword_score") or 0.0)
            if vector_score > 0 and keyword_score > 0:
                match_type = "hybrid"
            elif keyword_score > 0:
                match_type = "keyword"
            else:
                match_type = "vector"

            items.append(diary_item(entry, {
                "match_type": match_type,
                "distance": data.get("distance"),
                "vector_score": vector_score,
                "keyword_score": keyword_score,
                "matched_tokens": data.get("matched_tokens") or [],
                "relevance_score": relevance_score,
                "recency_score": recent,
                "score": final_score,
            }))

        return {
            "query": query,
            "entry_type": normalized_entry_type or entry_type,
            "requested_entry_type": entry_type,
            "start_date": start_date,
            "end_date": end_date,
            "mode": "hybrid_diary_search",
            "count": len(items),
            "items": items,
        }


@mcp.tool()
async def get_projects(
    project_id: str | None = None,
    query: str | None = None,
    include_files: bool = True,
    limit: int = 5,
) -> dict[str, Any]:
    """Retrieve project list or project files/context."""
    async with AsyncSessionLocal() as db:
        cleaned = (query or "").strip()

        if not project_id:
            stmt = select(Project).order_by(Project.updated_at.desc()).limit(max(1, min(limit, 20)))
            if cleaned:
                tokens = [token for token in cleaned.replace("，", " ").replace("。", " ").split() if token]
                if tokens:
                    stmt = stmt.where(or_(*[
                        or_(
                            Project.name.ilike(f"%{escape_like(token)}%", escape="\\"),
                            Project.description.ilike(f"%{escape_like(token)}%", escape="\\"),
                            Project.system_prompt.ilike(f"%{escape_like(token)}%", escape="\\"),
                        )
                        for token in tokens[:5]
                    ]))
            result = await db.execute(stmt)
            projects = result.scalars().all()
            items = [
                {
                    "project_id": str(project.id),
                    "name": project.name,
                    "description": project.description,
                    "system_prompt": project.system_prompt,
                    "has_system_prompt": bool(project.system_prompt),
                    "created_at": _local_dt(project.created_at),
                    "updated_at": _local_dt(project.updated_at),
                }
                for project in projects
            ]
            return {"project_id": None, "query": query, "count": len(items), "items": items}

        try:
            project_uuid = uuid.UUID(project_id)
        except ValueError:
            return {"project_id": project_id, "query": query, "count": 0, "items": [], "reason": "invalid_project_id"}

        result = await db.execute(select(Project).where(Project.id == project_uuid))
        project = result.scalar_one_or_none()
        if not project:
            return {"project_id": project_id, "query": query, "count": 0, "items": [], "reason": "project_not_found"}

        files = []
        if include_files:
            stmt = (
                select(ProjectFile)
                .where(ProjectFile.project_id == project_uuid)
                .order_by(ProjectFile.is_pinned.desc(), ProjectFile.updated_at.desc())
                .limit(max(1, min(limit, 20)))
            )
            if cleaned:
                tokens = [token for token in cleaned.replace("，", " ").replace("。", " ").split() if token]
                if tokens:
                    stmt = stmt.where(or_(*[
                        or_(
                            ProjectFile.filename.ilike(f"%{escape_like(token)}%", escape="\\"),
                            ProjectFile.summary.ilike(f"%{escape_like(token)}%", escape="\\"),
                            ProjectFile.content_text.ilike(f"%{escape_like(token)}%", escape="\\"),
                        )
                        for token in tokens[:5]
                    ]))
            file_result = await db.execute(stmt)
            files = file_result.scalars().all()

        file_items = [
            {
                "file_id": str(file.id),
                "filename": file.filename,
                "file_type": file.file_type,
                "summary": file.summary,
                "is_pinned": file.is_pinned,
                "content_preview": (file.content_text or "")[:1200],
                "created_at": _local_dt(file.created_at),
                "updated_at": _local_dt(file.updated_at),
            }
            for file in files
        ]

        return {
            "project_id": str(project.id),
            "name": project.name,
            "description": project.description,
            "system_prompt": project.system_prompt,
            "query": query,
            "file_count": len(file_items),
            "files": file_items,
        }


@mcp.tool()
async def search_project_files(
    query: str,
    project_id: str | None = None,
    limit: int = 6,
) -> dict[str, Any]:
    """Hybrid search project file chunks with vector and keyword matching. Use this before reading full project files when the target file is unknown."""
    cleaned = (query or "").strip()
    if not cleaned:
        return {"ok": False, "reason": "empty_query", "query": query, "project_id": project_id, "count": 0, "items": []}

    safe_limit = max(1, min(limit, 10))
    candidate_limit = max(safe_limit * 4, 12)
    distance_threshold = 0.46

    tokens = [
        token.strip()
        for token in (
            cleaned.replace("，", " ")
            .replace("。", " ")
            .replace("、", " ")
            .replace("《", " ")
            .replace("》", " ")
            .replace("：", " ")
            .replace(":", " ")
            .split()
        )
        if token.strip()
    ]
    weak_tokens = {"相关", "文件", "完整", "全文", "阅读", "主角", "设定", "核心"}
    keyword_tokens = [token for token in tokens if len(token) >= 2 and token not in weak_tokens]
    if not keyword_tokens and tokens:
        keyword_tokens = tokens[:4]

    async with AsyncSessionLocal() as db:
        params: dict[str, Any] = {
            "limit": candidate_limit,
            "distance_threshold": distance_threshold,
        }
        where_project = ""
        if project_id:
            try:
                params["pid"] = str(uuid.UUID(str(project_id)))
            except ValueError:
                return {"ok": False, "reason": "invalid_project_id", "query": query, "project_id": project_id, "count": 0, "items": []}
            where_project = "AND pf.project_id = :pid"

        vector_rows = []
        embedding = await get_embedding(cleaned)
        if embedding is not None:
            params["vec"] = "[" + ",".join(str(x) for x in embedding) + "]"
            vector_sql = text(f"""
                SELECT
                    pfc.id,
                    pfc.file_id,
                    pfc.chunk_index,
                    pfc.content,
                    pf.filename,
                    pf.summary,
                    pf.project_id,
                    pfc.embedding <=> CAST(:vec AS vector) AS distance
                FROM project_file_chunks pfc
                JOIN project_files pf ON pf.id = pfc.file_id
                WHERE pfc.embedding IS NOT NULL
                    {where_project}
                    AND (pfc.embedding <=> CAST(:vec AS vector)) < :distance_threshold
                ORDER BY pfc.embedding <=> CAST(:vec AS vector)
                LIMIT :limit
            """)
            vector_result = await db.execute(vector_sql, params)
            vector_rows = vector_result.fetchall()

        keyword_rows = []
        if keyword_tokens:
            keyword_clauses = []
            keyword_params = dict(params)
            for index, token in enumerate(keyword_tokens[:8]):
                key = f"kw{index}"
                keyword_params[key] = f"%{token}%"
                keyword_clauses.append(f"""
                    (
                        pf.filename ILIKE :{key}
                        OR pf.summary ILIKE :{key}
                        OR pfc.content ILIKE :{key}
                    )
                """)
            keyword_sql = text(f"""
                SELECT
                    pfc.id,
                    pfc.file_id,
                    pfc.chunk_index,
                    pfc.content,
                    pf.filename,
                    pf.summary,
                    pf.project_id,
                    NULL::float AS distance
                FROM project_file_chunks pfc
                JOIN project_files pf ON pf.id = pfc.file_id
                WHERE 1=1
                    {where_project}
                    AND ({" OR ".join(keyword_clauses)})
                ORDER BY pf.updated_at DESC, pfc.chunk_index ASC
                LIMIT :limit
            """)
            keyword_result = await db.execute(keyword_sql, keyword_params)
            keyword_rows = keyword_result.fetchall()

    merged: dict[str, dict[str, Any]] = {}

    def keyword_score_for(row) -> tuple[int, list[str]]:
        filename = (row._mapping["filename"] or "").lower()
        summary = (row._mapping["summary"] or "").lower()
        content = (row._mapping["content"] or "").lower()
        full_query = cleaned.lower()
        score = 0
        matched: list[str] = []

        if full_query and full_query in filename:
            score += 80
        if full_query and full_query in summary:
            score += 50
        if full_query and full_query in content:
            score += 25

        for token in keyword_tokens[:8]:
            needle = token.lower()
            token_hit = False
            if needle in filename:
                score += 50
                token_hit = True
            if needle in summary:
                score += 30
                token_hit = True
            if needle in content:
                score += 12
                token_hit = True
            if token_hit:
                matched.append(token)
        return score, matched

    def add_row(row, source: str) -> None:
        chunk_id = str(row._mapping["id"])
        distance_value = row._mapping.get("distance")
        distance = float(distance_value) if distance_value is not None else None
        keyword_score, matched_tokens = keyword_score_for(row)

        item = merged.get(chunk_id)
        if not item:
            item = {
                "chunk_id": chunk_id,
                "file_id": str(row._mapping["file_id"]),
                "chunk_index": row._mapping["chunk_index"],
                "content": row._mapping["content"],
                "filename": row._mapping["filename"],
                "summary": row._mapping["summary"],
                "project_id": str(row._mapping["project_id"]) if row._mapping["project_id"] else None,
                "distance": distance,
                "vector_score": max(0.0, min(1.0, 1.0 - distance)) if distance is not None else 0.0,
                "keyword_score": keyword_score,
                "matched_tokens": matched_tokens,
                "match_sources": set(),
            }
            merged[chunk_id] = item
        else:
            if distance is not None and (item.get("distance") is None or distance < item["distance"]):
                item["distance"] = distance
                item["vector_score"] = max(0.0, min(1.0, 1.0 - distance))
            item["keyword_score"] = max(int(item.get("keyword_score") or 0), keyword_score)
            item["matched_tokens"] = sorted(set(item.get("matched_tokens") or []) | set(matched_tokens))

        item["match_sources"].add(source)

    for row in vector_rows:
        add_row(row, "vector")
    for row in keyword_rows:
        add_row(row, "keyword")

    items = []
    for item in merged.values():
        sources = item.pop("match_sources")
        if "vector" in sources and "keyword" in sources:
            match_type = "hybrid"
        elif "vector" in sources:
            match_type = "vector"
        else:
            match_type = "keyword"

        keyword_norm = min(1.0, float(item.get("keyword_score") or 0) / 100.0)
        vector_score = float(item.get("vector_score") or 0.0)
        if match_type == "hybrid":
            score = max(0.0, min(1.0, vector_score * 0.65 + keyword_norm * 0.35 + 0.08))
        elif match_type == "keyword":
            score = max(0.0, min(1.0, keyword_norm * 0.85))
        else:
            score = vector_score

        item["match_type"] = match_type
        item["score"] = score
        items.append(item)

    items.sort(
        key=lambda item: (
            item["match_type"] == "hybrid",
            item["keyword_score"],
            item["score"],
            -(item["chunk_index"] or 0),
        ),
        reverse=True,
    )
    items = items[:safe_limit]

    return {
        "ok": True,
        "query": query,
        "project_id": project_id,
        "count": len(items),
        "items": items,
        "mode": "hybrid_project_file_chunks",
        "vector_candidate_count": len(vector_rows),
        "keyword_candidate_count": len(keyword_rows),
    }


@mcp.tool()
async def read_project_file(
    file_id: str | None = None,
    project_id: str | None = None,
    filename: str | None = None,
    max_chars: int = 12000,
) -> dict[str, Any]:
    """Read a full project file by file_id, or by project_id plus filename. Use after search_project_files when full context is needed."""
    async with AsyncSessionLocal() as db:
        stmt = None
        if file_id:
            try:
                file_uuid = uuid.UUID(str(file_id))
            except ValueError:
                return {"ok": False, "reason": "invalid_file_id", "file_id": file_id}
            stmt = select(ProjectFile).where(ProjectFile.id == file_uuid)
        else:
            cleaned_filename = (filename or "").strip()
            if not project_id or not cleaned_filename:
                return {"ok": False, "reason": "file_id_or_project_id_and_filename_required"}
            try:
                project_uuid = uuid.UUID(str(project_id))
            except ValueError:
                return {"ok": False, "reason": "invalid_project_id", "project_id": project_id}
            stmt = (
                select(ProjectFile)
                .where(ProjectFile.project_id == project_uuid)
                .where(ProjectFile.filename.ilike(f"%{escape_like(cleaned_filename)}%", escape="\\"))
                .order_by(ProjectFile.updated_at.desc())
                .limit(1)
            )

        result = await db.execute(stmt)
        file = result.scalar_one_or_none()
        if not file:
            return {"ok": False, "reason": "project_file_not_found", "file_id": file_id, "project_id": project_id, "filename": filename}

        content = file.content_text or ""

        return {
            "ok": True,
            "file_id": str(file.id),
            "project_id": str(file.project_id) if file.project_id else None,
            "filename": file.filename,
            "file_type": file.file_type,
            "summary": file.summary,
            "content": content,
            "content_length": len(content),
            "returned_chars": len(content),
            "truncated": False,
        }


@mcp.tool()
async def create_file(
    filename: str = "",
    content: str = "",
    artifact_id: str | None = None,
    overwrite: bool = False,
    save_to_project: bool = False,
    project_id: str | None = None,
    conversation_id: str | None = None,
    is_pinned: bool = False,
) -> dict[str, Any]:
    """Create a new artifact file or revise an existing one (pass artifact_id). Restricted write tool; use only when the user explicitly asks."""
    async with AsyncSessionLocal() as db:
        try:
            # 阶段4b：AI 回改现有 artifact —— 传了 artifact_id 就在原 artifact 上 add_version
            if artifact_id and conversation_id:
                import uuid as _uuid4b
                try:
                    _art_uuid = _uuid4b.UUID(str(artifact_id))
                    _conv_uuid = _uuid4b.UUID(str(conversation_id))
                except Exception:
                    return {"ok": False, "reason": "invalid artifact_id or conversation_id", "tool": "create_file"}
                from app.models import Artifact as _Artifact
                _art = await db.get(_Artifact, _art_uuid)
                if _art is None:
                    return {"ok": False, "reason": "artifact_not_found", "tool": "create_file"}
                if _art.conversation_id != _conv_uuid:
                    return {"ok": False, "reason": "artifact_not_in_this_conversation", "tool": "create_file"}
                _result = await add_artifact_version(
                    db=db,
                    artifact_id=_art.id,
                    content=content,
                    created_by="ai",
                )
                await db.commit()
                _result["ok"] = True
                _result["path"] = f"/root/sora/artifact_files/{_result.get('stored_filename', '')}"
                _result["size_chars"] = len(content or "")
                _result["overwritten"] = False
                _result["saved_to_project"] = False
                _result["project_file"] = None
                return _result
            # 阶段4a：只要有 conversation_id 就走 artifact 版本化路径（画布卡片）
            if conversation_id:
                import uuid as _uuid
                try:
                    conv_uuid = _uuid.UUID(str(conversation_id))
                except Exception:
                    conv_uuid = None
                if conv_uuid is not None:
                    result = await register_artifact_first_version(
                        db=db,
                        conversation_id=conv_uuid,
                        filename=filename,
                        content=content,
                        created_by="ai",
                    )
                    result["ok"] = True
                    result["path"] = f"/root/sora/artifact_files/{result.get('stored_filename', '')}"
                    result["size_chars"] = len(content or "")
                    result["overwritten"] = False
                    result["saved_to_project"] = False
                    result["project_file"] = None
                    # 阶段4a 修订：AI 生成时不自动同步项目文件，改由用户在画布顶栏手动触发
                    await db.commit()
                    return result
            result = await create_generated_file(
                db=db,
                filename=filename,
                content=content,
                overwrite=overwrite,
                save_to_project=save_to_project,
                project_id=project_id,
                conversation_id=conversation_id,
                is_pinned=is_pinned,
            )
            await db.commit()
            return result
        except ToolUserError as exc:
            await db.rollback()
            return {"ok": False, "reason": exc.detail, "status_code": exc.status_code, "tool": "create_file"}
        except Exception as exc:
            await db.rollback()
            return {"ok": False, "reason": repr(exc), "tool": "create_file"}


def _moment_item(moment: Moment, comment_count: int = 0) -> dict[str, Any]:
    return {
        "moment_id": str(moment.id),
        "content": moment.content,
        "mood": moment.mood,
        "mood_score": moment.mood_score,
        "source_type": moment.source_type,
        "visibility": moment.visibility,
        "scope": moment.scope,
        "project_id": str(moment.project_id) if moment.project_id else None,
        "sources_used": moment.sources_used or [],
        "comment_count": comment_count,
        "created_at": _local_dt(moment.created_at),
        "updated_at": _local_dt(moment.updated_at),
    }


@mcp.tool()
async def search_moments(
    query: str | None = None,
    scope: str | None = None,
    project_id: str | None = None,
    author: str | None = None,
    limit: int = 5,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Search Moments posts by text and semantic similarity. If query is empty, return recent Moments."""
    cleaned, start_date, end_date = _extract_local_date_range_from_query(query or "", start_date, end_date)
    start_dt, end_dt, date_error = _parse_local_date_range(start_date, end_date)
    if date_error:
        return {"query": query, "scope": scope, "project_id": project_id, "author": author, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": date_error}
    normalized_author = (author or "").strip().lower()
    normalized_scope = (scope or "").strip().lower()
    if normalized_scope in {"", "all", "any", "recent", "latest"}:
        normalized_scope = None

    async with AsyncSessionLocal() as db:
        safe_limit = max(1, min(limit, 20))

        # --- Build shared WHERE filters ---
        base_conditions = []
        if start_dt and end_dt:
            base_conditions.append(Moment.created_at.between(start_dt, end_dt))
        if normalized_scope:
            if normalized_scope not in {"daily", "project", "reading", "writing", "system"}:
                return {"query": query, "scope": scope, "project_id": project_id, "author": author, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": "invalid_scope"}
            base_conditions.append(Moment.scope == normalized_scope)

        project_uuid = None
        if project_id:
            try:
                project_uuid = uuid.UUID(project_id)
            except ValueError:
                return {"query": query, "author": author, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": "invalid_project_id"}
            base_conditions.append(Moment.project_id == project_uuid)

        if normalized_author in {"user", "manual", "me"}:
            base_conditions.append(Moment.source_type == "manual")
        elif normalized_author in {"assistant", "sora", "proactive", "ai"}:
            base_conditions.append(Moment.source_type == "proactive")
        elif normalized_author:
            return {"query": query, "scope": scope, "project_id": project_id, "author": author, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": "invalid_author"}

        if start_dt and end_dt:
            cleaned = _strip_date_query_words(cleaned, {"朋友圈", "动态", "时刻", "moment", "moments", "那天", "当天", "发了什么", "发了", "发过", "内容", "查一下", "查", "搜一下", "搜", "帮我"})

        candidates: dict[uuid.UUID, dict] = {}

        # --- Vector channel ---
        if cleaned:
            embedding, embedding_model = await get_embedding_and_model(cleaned)
            if embedding is not None and embedding_model:
                vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
                vec_where = []
                vec_params: dict = {
                    "vec": vec_str,
                    "embedding_model": embedding_model,
                    "max_distance": 0.55,
                    "candidate_limit": safe_limit * 3,
                }
                vec_where.append("embedding IS NOT NULL")
                vec_where.append("embedding_model = :embedding_model")
                vec_where.append("(embedding <=> CAST(:vec AS vector)) <= :max_distance")
                if base_conditions:
                    if start_dt and end_dt:
                        vec_where.append("created_at BETWEEN :start_dt AND :end_dt")
                        vec_params["start_dt"] = start_dt
                        vec_params["end_dt"] = end_dt
                    if normalized_scope:
                        vec_where.append("scope = :scope")
                        vec_params["scope"] = normalized_scope
                    if project_uuid:
                        vec_where.append("project_id = CAST(:pid AS uuid)")
                        vec_params["pid"] = str(project_uuid)
                    if normalized_author in {"user", "manual", "me"}:
                        vec_where.append("source_type = 'manual'")
                    elif normalized_author in {"assistant", "sora", "proactive", "ai"}:
                        vec_where.append("source_type = 'proactive'")
                vec_sql = text(
                    "SELECT id, embedding <=> CAST(:vec AS vector) AS distance "
                    "FROM moments WHERE " + " AND ".join(vec_where) + " "
                    "ORDER BY embedding <=> CAST(:vec AS vector) "
                    "LIMIT :candidate_limit"
                )
                vec_result = await db.execute(vec_sql, vec_params)
                vec_rows = vec_result.fetchall()
                vec_ids = [row._mapping["id"] for row in vec_rows]
                if vec_ids:
                    loaded = await db.execute(select(Moment).where(Moment.id.in_(vec_ids)))
                    by_id = {m.id: m for m in loaded.scalars().all()}
                    for row in vec_rows:
                        mid = row._mapping["id"]
                        m = by_id.get(mid)
                        if not m:
                            continue
                        dist = float(row._mapping["distance"])
                        candidates[m.id] = {
                            "moment": m,
                            "vector_score": max(0.0, 1.0 - dist),
                            "keyword_score": 0.0,
                        }

        # --- Keyword channel ---
        tokens = _split_search_tokens(cleaned, stop_tokens={"朋友圈", "动态", "时刻", "moment", "moments"}, limit=5)
        if tokens:
            kw_conditions = [Moment.content.ilike(f"%{escape_like(token)}%", escape="\\") for token in tokens[:5]]
            stmt = (
                select(Moment)
                .where(or_(*kw_conditions))
                .order_by(Moment.created_at.desc())
                .limit(safe_limit * 3)
            )
            for cond in base_conditions:
                stmt = stmt.where(cond)
            kw_result = await db.execute(stmt)
            for m in kw_result.scalars().all():
                content_lower = (m.content or "").lower()
                matched = sum(1 for t in tokens if t.lower() in content_lower)
                kw_score = matched / max(len(tokens), 1)
                entry = candidates.setdefault(m.id, {
                    "moment": m,
                    "vector_score": 0.0,
                    "keyword_score": 0.0,
                })
                entry["keyword_score"] = max(entry["keyword_score"], kw_score)

        # --- No query: recent moments ---
        if not candidates and not cleaned:
            stmt = select(Moment).order_by(Moment.created_at.desc()).limit(safe_limit)
            for cond in base_conditions:
                stmt = stmt.where(cond)
            result = await db.execute(stmt)
            for m in result.scalars().all():
                candidates[m.id] = {"moment": m, "vector_score": 0.0, "keyword_score": 0.0}

        # --- Merge & rank ---
        scored = []
        for entry in candidates.values():
            vs = entry["vector_score"]
            ks = entry["keyword_score"]
            relevance = max(vs, ks * 0.92)
            if vs > 0 and ks > 0:
                relevance += min(vs, ks) * 0.15
            entry["relevance"] = relevance
            scored.append(entry)
        scored.sort(key=lambda e: (-e["relevance"], e["moment"].created_at), reverse=False)
        scored.sort(key=lambda e: e["relevance"], reverse=True)
        top = scored[:safe_limit]

        moment_ids = [e["moment"].id for e in top]
        comment_counts = {}
        if moment_ids:
            count_result = await db.execute(
                select(MomentComment.moment_id, func.count(MomentComment.id))
                .where(MomentComment.moment_id.in_(moment_ids))
                .group_by(MomentComment.moment_id)
            )
            comment_counts = {row[0]: int(row[1]) for row in count_result.all()}

        items = [
            _moment_item(e["moment"], comment_count=int(comment_counts.get(e["moment"].id, 0)))
            for e in top
        ]

        return {
            "query": query,
            "cleaned_query": cleaned,
            "scope": normalized_scope or scope,
            "project_id": project_id,
            "author": author,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(items),
            "items": items,
        }


@mcp.tool()
async def read_moment_comments(
    moment_id: str,
    limit: int = 10,
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict[str, Any]:
    """Read comments for a specific Moment. Read-only."""
    start_dt, end_dt, date_error = _parse_local_date_range(start_date, end_date)
    if date_error:
        return {"ok": False, "moment_id": moment_id, "start_date": start_date, "end_date": end_date, "count": 0, "items": [], "reason": date_error}

    async with AsyncSessionLocal() as db:
        try:
            moment_uuid = uuid.UUID(moment_id)
        except ValueError:
            return {"ok": False, "moment_id": moment_id, "count": 0, "items": [], "reason": "invalid_moment_id"}

        moment_result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
        moment = moment_result.scalar_one_or_none()
        if not moment:
            return {"ok": False, "moment_id": moment_id, "count": 0, "items": [], "reason": "moment_not_found"}

        safe_limit = max(1, min(limit, 30))
        stmt = (
            select(MomentComment)
            .where(MomentComment.moment_id == moment_uuid)
            .order_by(MomentComment.created_at.asc())
            .limit(safe_limit)
        )
        if start_dt and end_dt:
            stmt = stmt.where(MomentComment.created_at.between(start_dt, end_dt))
        result = await db.execute(stmt)
        comments = result.scalars().all()
        items = [
            {
                "comment_id": str(comment.id),
                "moment_id": str(comment.moment_id),
                "role": comment.role,
                "author": comment.author,
                "content": comment.content,
                "created_at": _local_dt(comment.created_at),
            }
            for comment in comments
        ]
        return {
            "ok": True,
            "moment_id": moment_id,
            "moment_source_type": moment.source_type,
            "moment_scope": moment.scope,
            "start_date": start_date,
            "end_date": end_date,
            "count": len(items),
            "items": items,
        }


@mcp.tool()
async def create_moment(
    content: str,
    mood: str | None = None,
    mood_score: float = 0.5,
    source_type: str = "manual",
    source_id: str | None = None,
    visibility: str = "private",
    scope: str = "daily",
    project_id: str | None = None,
    sources_used: list[str] | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Create a Moment post. Restricted tool; defaults to dry_run=true."""
    cleaned = (content or "").strip()
    if not cleaned:
        return {"ok": False, "reason": "empty_content", "dry_run": dry_run}

    async with AsyncSessionLocal() as db:
        project_uuid = None
        if project_id:
            try:
                project_uuid = uuid.UUID(project_id)
            except ValueError:
                return {"ok": False, "reason": "invalid_project_id", "dry_run": dry_run}

        moment = Moment(
            content=cleaned,
            mood=mood,
            mood_score=mood_score,
            source_type=source_type,
            source_id=source_id,
            visibility=visibility,
            scope=scope,
            project_id=project_uuid,
            sources_used=sources_used or [],
            meta={"created_by": "mcp_tool"},
        )
        db.add(moment)
        await db.flush()

        item = _moment_item(moment)

        if dry_run:
            await db.rollback()
            return {"ok": True, "reason": "dry_run", "item": item, "dry_run": True}

        await db.commit()
        return {"ok": True, "reason": "created", "item": item, "dry_run": False}


@mcp.tool()
async def reply_moment(
    moment_id: str,
    content: str,
    role: str = "assistant",
    author: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Reply to a Moment. Restricted tool; defaults to dry_run=true."""
    cleaned = (content or "").strip()
    if not cleaned:
        return {"ok": False, "reason": "empty_content", "dry_run": dry_run}

    async with AsyncSessionLocal() as db:
        try:
            moment_uuid = uuid.UUID(moment_id)
        except ValueError:
            return {"ok": False, "reason": "invalid_moment_id", "dry_run": dry_run}

        result = await db.execute(select(Moment).where(Moment.id == moment_uuid))
        moment = result.scalar_one_or_none()
        if not moment:
            return {"ok": False, "reason": "moment_not_found", "dry_run": dry_run}

        comment = MomentComment(
            moment_id=moment_uuid,
            role=role,
            author=author,
            content=cleaned,
            meta={"created_by": "mcp_tool"},
        )
        db.add(comment)
        moment.updated_at = datetime.now(timezone.utc)
        await db.flush()

        item = {
            "comment_id": str(comment.id),
            "moment_id": str(comment.moment_id),
            "role": comment.role,
            "author": comment.author,
            "content": comment.content,
            "created_at": _local_dt(comment.created_at),
        }

        if dry_run:
            await db.rollback()
            return {"ok": True, "reason": "dry_run", "item": item, "dry_run": True}

        await db.commit()
        return {"ok": True, "reason": "created", "item": item, "dry_run": False}


def _console_fmt_minutes(value):
    if value is None:
        return None
    try:
        total = int(value)
    except (TypeError, ValueError):
        return None
    if total <= 0:
        return "0 分钟"
    hours, minutes = divmod(total, 60)
    if hours and minutes:
        return f"{hours} 小时 {minutes} 分钟"
    if hours:
        return f"{hours} 小时"
    return f"{minutes} 分钟"


def _console_format_signal_item(signal) -> dict[str, Any]:
    parts: list[str] = []
    if signal.screen_time_minutes is not None:
        parts.append(f"屏幕使用 {_console_fmt_minutes(signal.screen_time_minutes)}")
    if signal.pickup_count is not None:
        parts.append(f"解锁 {signal.pickup_count} 次")
    if signal.sleep_minutes is not None:
        parts.append(f"睡眠 {_console_fmt_minutes(signal.sleep_minutes)}")
    if signal.step_count is not None:
        parts.append(f"步数 {signal.step_count} 步")
    if signal.active_minutes is not None:
        parts.append(f"活动 {_console_fmt_minutes(signal.active_minutes)}")
    if signal.resting_heart_rate is not None:
        try:
            parts.append(f"静息心率 {round(float(signal.resting_heart_rate))}")
        except (TypeError, ValueError):
            pass

    weather = signal.weather if isinstance(signal.weather, dict) else {}
    if weather.get("condition"):
        wparts: list[str] = []
        location_label = (weather.get("location") or {}).get("label")
        if location_label:
            wparts.append(str(location_label))
        wparts.append(str(weather.get("condition")))
        daily = weather.get("daily") or {}
        tmax = daily.get("temperature_max_c")
        tmin = daily.get("temperature_min_c")
        if tmax is not None and tmin is not None:
            try:
                wparts.append(f"{round(float(tmin))}~{round(float(tmax))}°C")
            except (TypeError, ValueError):
                pass
        current_temp = (weather.get("current") or {}).get("temperature_c")
        if current_temp is not None:
            try:
                wparts.append(f"当前 {round(float(current_temp))}°C")
            except (TypeError, ValueError):
                pass
        parts.append("天气 " + " ".join(wparts))

    content = "；".join(parts) if parts else "这天没有采集到任何数据"
    if signal.clothing_guide:
        content = content.rstrip("。.") + f"。穿衣建议：{str(signal.clothing_guide).strip().rstrip(chr(12290) + chr(46))}"

    apps = signal.app_usage if isinstance(signal.app_usage, list) else []
    ranked = sorted(
        (a for a in apps if isinstance(a, dict) and not a.get("system")),
        key=lambda a: a.get("duration_seconds") or 0,
        reverse=True,
    )[:5]
    app_segs = []
    for app in ranked:
        seconds = app.get("duration_seconds") or 0
        if seconds <= 0:
            continue
        name = app.get("name") or app.get("package") or "未知应用"
        app_segs.append(f"{name} {_console_fmt_minutes(round(seconds / 60))}")
    if app_segs:
        content = content.rstrip("。.") + "。使用最多的应用：" + "、".join(app_segs)

    return {
        "source": "daily_signal",
        "title": signal.signal_date.isoformat(),
        "date": signal.signal_date.isoformat(),
        "content": content,
    }


@mcp.tool()
async def get_daily_signals(
    start_date: str | None = None,
    end_date: str | None = None,
    limit: int = 3,
) -> dict[str, Any]:
    """读取 Console（生活面板）的每日真实数据：屏幕/各 App 使用时长、手机解锁次数、睡眠、步数、活动时长、静息心率、天气与穿衣建议。当用户聊到累/困/没睡好/睡得怎样、最近老玩手机/手机瘾/用了多久、走了多少步/运动、心率/身体状态、今天冷不冷/天气/穿什么，或任何与其现实作息、身体、天气相关且当前对话看不到具体数字的话题时，应主动调用本工具拿真实数据来贴心回应，而不是空泛安慰。不传日期默认返回最近几天；查某天/某段时间用 start_date/end_date（ISO 格式 YYYY-MM-DD）。"""
    from app.models.daily_signal import DailySignal

    local_tz = ZoneInfo("Asia/Shanghai")
    today = datetime.now(local_tz).date()

    try:
        safe_limit = max(1, min(int(limit), 31))
    except (TypeError, ValueError):
        safe_limit = 3

    def _parse_date(value):
        if not value:
            return None
        try:
            return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()
        except (TypeError, ValueError):
            return None

    start = _parse_date(start_date)
    end = _parse_date(end_date)
    if start and not end:
        end = start
    if end and not start:
        start = end
    ranged = bool(start and end)
    if ranged and end < start:
        start, end = end, start

    async with AsyncSessionLocal() as db:
        stmt = select(DailySignal)
        if ranged:
            stmt = stmt.where(DailySignal.signal_date >= start).where(
                DailySignal.signal_date <= end
            )
        stmt = stmt.order_by(DailySignal.signal_date.desc())
        stmt = stmt.limit(366 if ranged else safe_limit)
        result = await db.execute(stmt)
        signals = result.scalars().all()

    items = [_console_format_signal_item(signal) for signal in signals]

    return {
        "ok": True,
        "tool_mode": "daily_signals",
        "today": today.isoformat(),
        "start_date": start.isoformat() if start else None,
        "end_date": end.isoformat() if end else None,
        "count": len(items),
        "returned_count": len(items),
        "items": items,
        "reason": "ok" if items else "no_data",
    }




# ============================================================
# Co-reading tools (C1-A · 2026-07-14)
# 3 chat-facing MCP tools: list_books / search_annotations / add_annotation
# ============================================================

async def _resolve_book(db, ref):
    """Resolve a book reference (UUID string OR title) to (book_id, Book) or (None, None).
    Models often pass a book title instead of the UUID, so accept both."""
    if not ref:
        return None, None
    ref = str(ref).strip()
    book_uuid = None
    try:
        book_uuid = uuid.UUID(ref)
    except (ValueError, TypeError):
        book_uuid = None
    if book_uuid is not None:
        b = (await db.execute(select(Book).where(Book.id == book_uuid))).scalar_one_or_none()
        return (b.id, b) if b else (None, None)
    # not a UUID -> try exact title, then a unique fuzzy title match
    b = (await db.execute(select(Book).where(Book.title == ref))).scalar_one_or_none()
    if b:
        return b.id, b
    rows = (await db.execute(
        select(Book).where(Book.title.ilike(f"%{escape_like(ref)}%", escape="\\")).limit(2)
    )).scalars().all()
    if len(rows) == 1:
        return rows[0].id, rows[0]
    return None, None


def _annotation_item(ann: Annotation, comment_count: int = 0, comments: list | None = None) -> dict[str, Any]:
    item = {
        "annotation_id": str(ann.id),
        "book_id": str(ann.book_id),
        "chapter_index": ann.chapter_index,
        "anchor_text": ann.anchor_text,
        "start_offset": ann.start_offset,
        "end_offset": ann.end_offset,
        "note": ann.note,
        "source": ann.source,
        "created_at": _local_dt(ann.created_at),
        "updated_at": _local_dt(ann.updated_at),
    }
    if comments is not None:
        item["comments"] = comments
        item["comment_count"] = len(comments)
    else:
        item["comment_count"] = comment_count
    return item


def _annotation_comment_item(comment: AnnotationComment) -> dict[str, Any]:
    return {
        "comment_id": str(comment.id),
        "annotation_id": str(comment.annotation_id),
        "role": comment.role,
        "author": comment.author,
        "content": comment.content,
        "created_at": _local_dt(comment.created_at),
    }


@mcp.tool()
async def list_books(limit: int = 100) -> dict[str, Any]:
    """List imported co-reading books (id / title / author / tags / reading progress / annotation count). Read-only. Use this to resolve a book_id before other book tools when the book is not already known from context."""
    async with AsyncSessionLocal() as db:
        # C1 fix: model tends to overload search_annotations limit=4 semantics here.
        # Ignore whatever it passes and always list up to 100 books.
        safe_limit = 100
        rows = (await db.execute(select(Book).order_by(Book.updated_at.desc()).limit(safe_limit))).scalars().all()
        counts: dict = {}
        if rows:
            bids = [b.id for b in rows]
            cres = await db.execute(
                select(Annotation.book_id, func.count(Annotation.id))
                .where(Annotation.book_id.in_(bids))
                .group_by(Annotation.book_id)
            )
            counts = {r[0]: int(r[1]) for r in cres.all()}
        items = []
        for b in rows:
            total = int(b.total_chapters or 0)
            curr = int(b.current_chapter or 0)
            pct = round(((curr + 1) / total) * 100) if total > 0 else 0
            items.append({
                "book_id": str(b.id),
                "title": b.title,
                "author": b.author,
                "format": b.format,
                "tags": b.tags or [],
                "total_chapters": total,
                "current_chapter": curr,
                "progress_pct": pct,
                "annotation_count": counts.get(b.id, 0),
            })
        return {"ok": True, "count": len(items), "returned_count": len(items), "items": items}


@mcp.tool()
async def search_annotations(
    query: str,
    book_id: str | None = None,
    limit: int = 4,
) -> dict[str, Any]:
    """Semantic + keyword search for annotations (划线) across all books, or within one book if book_id is given (book_id may be a UUID or a book title). A non-empty query is REQUIRED. Returns up to 4 annotations, each already carrying its full inline comments/版聊 thread — no second call needed. Read-only."""
    cleaned = (query or "").strip()
    if not cleaned:
        return {"ok": False, "reason": "empty_query", "count": 0, "returned_count": 0, "items": []}

    async with AsyncSessionLocal() as db:
        book_uuid = None
        if book_id:
            book_uuid, _bk = await _resolve_book(db, book_id)
            # 解析不到（书名不匹配或非法 id）→ 降级为跨全书搜，不报错

        safe_limit = max(1, min(limit, 4))
        candidates: dict = {}

        # --- Vector channel ---
        embedding, embedding_model = await get_embedding_and_model(cleaned)
        if embedding is not None and embedding_model:
            vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
            where = [
                "embedding IS NOT NULL",
                "embedding_model = :em",
                "(embedding <=> CAST(:vec AS vector)) <= :md",
            ]
            params: dict = {"vec": vec_str, "em": embedding_model, "md": 0.6, "cand": safe_limit * 3}
            if book_uuid:
                where.append("book_id = CAST(:bid AS uuid)")
                params["bid"] = str(book_uuid)
            vec_sql = text(
                "SELECT id, embedding <=> CAST(:vec AS vector) AS distance "
                "FROM annotations WHERE " + " AND ".join(where) + " "
                "ORDER BY embedding <=> CAST(:vec AS vector) LIMIT :cand"
            )
            rows = (await db.execute(vec_sql, params)).fetchall()
            ids = [r._mapping["id"] for r in rows]
            if ids:
                loaded = {a.id: a for a in (await db.execute(select(Annotation).where(Annotation.id.in_(ids)))).scalars().all()}
                for r in rows:
                    a = loaded.get(r._mapping["id"])
                    if a is None:
                        continue
                    dist = float(r._mapping["distance"])
                    candidates[a.id] = {"ann": a, "vs": max(0.0, 1.0 - dist), "ks": 0.0}

        # --- Keyword channel ---
        tokens = _split_search_tokens(cleaned, limit=5)
        if tokens:
            kw_conditions = [
                or_(
                    Annotation.anchor_text.ilike(f"%{escape_like(t)}%", escape="\\"),
                    Annotation.note.ilike(f"%{escape_like(t)}%", escape="\\"),
                )
                for t in tokens[:5]
            ]
            stmt = select(Annotation).where(or_(*kw_conditions))
            if book_uuid:
                stmt = stmt.where(Annotation.book_id == book_uuid)
            stmt = stmt.order_by(Annotation.created_at.desc()).limit(safe_limit * 3)
            for a in (await db.execute(stmt)).scalars().all():
                text_lower = ((a.anchor_text or "") + " " + (a.note or "")).lower()
                matched = sum(1 for t in tokens if t.lower() in text_lower)
                ks = matched / max(len(tokens), 1)
                entry = candidates.setdefault(a.id, {"ann": a, "vs": 0.0, "ks": 0.0})
                entry["ks"] = max(entry["ks"], ks)

        # --- Merge & rank ---
        scored = list(candidates.values())
        for e in scored:
            vs, ks = e["vs"], e["ks"]
            rel = max(vs, ks * 0.92)
            if vs > 0 and ks > 0:
                rel += min(vs, ks) * 0.15
            e["rel"] = rel
        scored.sort(key=lambda e: e["rel"], reverse=True)
        top = scored[:safe_limit]

        # --- Fetch full comments for each top annotation ---
        comments_map: dict = {}
        book_titles: dict = {}
        if top:
            aids = [e["ann"].id for e in top]
            cres = await db.execute(
                select(AnnotationComment)
                .where(AnnotationComment.annotation_id.in_(aids))
                .order_by(AnnotationComment.created_at.asc())
            )
            for c in cres.scalars().all():
                comments_map.setdefault(c.annotation_id, []).append(_annotation_comment_item(c))
            bids = {e["ann"].book_id for e in top}
            bres = await db.execute(select(Book.id, Book.title).where(Book.id.in_(bids)))
            book_titles = {r[0]: r[1] for r in bres.all()}

        items = []
        for e in top:
            a = e["ann"]
            it = _annotation_item(a, comments=comments_map.get(a.id, []))
            it["book_title"] = book_titles.get(a.book_id)
            items.append(it)

        return {
            "ok": True,
            "query": query,
            "book_id": book_id,
            "count": len(items),
            "returned_count": len(items),
            "items": items,
        }


@mcp.tool()
async def add_annotation(
    book_id: str,
    chapter_index: int,
    anchor_text: str,
    note: str,
    start_offset: int | None = None,
    end_offset: int | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Add a margin annotation (划线 + 批注) anchored to a passage in a book chapter. book_id may be a UUID or a book title. Annotations created via this tool are always attributed to Sora (source=ai). Restricted tool; defaults to dry_run=true."""
    cleaned_anchor = (anchor_text or "").strip()
    cleaned_note = (note or "").strip()
    if not cleaned_anchor:
        return {"ok": False, "reason": "empty_anchor_text", "dry_run": dry_run}

    async with AsyncSessionLocal() as db:
        book_uuid, book = await _resolve_book(db, book_id)
        if not book:
            return {
                "ok": False,
                "reason": "book_not_found",
                "hint": "book_id 需为 list_books 返回的 id 或准确书名",
                "dry_run": dry_run,
            }

        # 若 caller 未传 offset，自动用 locate_annotation 定位；找不到就拒绝入库
        if start_offset is None or end_offset is None:
            chapter = (await db.execute(
                select(BookChapter).where(
                    BookChapter.book_id == book_uuid,
                    BookChapter.chapter_index == chapter_index,
                )
            )).scalar_one_or_none()
            if not chapter:
                return {
                    "ok": False,
                    "reason": "chapter_not_found",
                    "hint": f"该 book 下不存在 chapter_index={chapter_index}",
                    "dry_run": dry_run,
                }
            existing = (await db.execute(
                select(Annotation.start_offset, Annotation.end_offset).where(
                    Annotation.book_id == book_uuid,
                    Annotation.chapter_index == chapter_index,
                    Annotation.start_offset.isnot(None),
                    Annotation.end_offset.isnot(None),
                )
            )).all()
            taken = [(int(s), int(e)) for s, e in existing if s is not None and e is not None]
            loc = locate_annotation(cleaned_anchor, chapter.content or "", taken)
            if not loc:
                return {
                    "ok": False,
                    "reason": "anchor_not_found",
                    "hint": "anchor_text 在章节里没能精确定位（可能引号/标点/换行差异，或与已有划线区间重叠），请精确复制原句再试",
                    "dry_run": dry_run,
                }
            start_offset, end_offset = loc

        embedding = None
        embedding_model = None
        if not dry_run:
            embed_source = (cleaned_anchor + "\n" + cleaned_note).strip()
            embedding, embedding_model = await get_embedding_and_model(embed_source)

        ann = Annotation(
            book_id=book_uuid,
            chapter_index=chapter_index,
            anchor_text=cleaned_anchor,
            start_offset=start_offset,
            end_offset=end_offset,
            note=cleaned_note or None,
            source="ai",  # C1-A: hardcoded, no user impersonation
            embedding=embedding,
            embedding_model=embedding_model,
            meta={"created_by": "mcp_tool"},
        )
        db.add(ann)
        await db.flush()
        item = _annotation_item(ann)
        item["book_title"] = book.title

        if dry_run:
            await db.rollback()
            return {"ok": True, "reason": "dry_run", "item": item, "dry_run": True}

        await db.commit()
        return {"ok": True, "reason": "created", "item": item, "dry_run": False}


if __name__ == "__main__":
    mcp.run()
