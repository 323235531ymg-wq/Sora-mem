from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import httpx

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Conversation, Message
from app.models.memory import Memory
from app.models.diary import Diary
from app.models.app_setting import AppSetting
from app.models.project import Project
from app.models.moment import Moment
from app.config import settings
from app.utils.llm import memory_completion
from app.utils.moment_sources import choose_moment_sources
from app.utils.moment_generation import create_generated_moment
from app.ws import broadcast_event

PROACTIVE_IDLE_MINUTES = 90
PROACTIVE_COOLDOWN_MINUTES = 90
PROACTIVE_SLEEP_START = "00:00"
PROACTIVE_SLEEP_END = "08:30"
PROACTIVE_SLEEP_TIMEZONE = "Asia/Shanghai"


async def get_setting(db: AsyncSession, key: str, default: str) -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default



async def get_profile_names(db: AsyncSession) -> tuple[str, str]:
    assistant_name = await get_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_setting(db, "profile_user_name", "用户")
    assistant_name = (assistant_name or "Sora").strip() or "Sora"
    user_name = (user_name or "用户").strip() or "用户"
    return assistant_name, user_name


def get_current_time_context() -> str:
    now = datetime.now(ZoneInfo(PROACTIVE_SLEEP_TIMEZONE))
    weekdays = "一二三四五六日"
    weekday = weekdays[now.weekday()]
    return f"{now:%Y-%m-%d %H:%M}，星期{weekday}，{PROACTIVE_SLEEP_TIMEZONE}"


async def get_int_setting(db: AsyncSession, key: str, default: int, min_value: int = 1, max_value: int = 1440) -> int:
    raw = await get_setting(db, key, str(default))
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(min_value, min(value, max_value))


def parse_hhmm(value: str, default: str) -> tuple[int, int]:
    raw = value or default
    try:
        hour_text, minute_text = raw.split(":", 1)
        hour = int(hour_text)
        minute = int(minute_text)
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    except Exception:
        pass

    fallback_hour, fallback_minute = default.split(":", 1)
    return int(fallback_hour), int(fallback_minute)


def is_time_in_range(now_minutes: int, start_minutes: int, end_minutes: int) -> bool:
    if start_minutes == end_minutes:
        return False
    if start_minutes < end_minutes:
        return start_minutes <= now_minutes < end_minutes
    return now_minutes >= start_minutes or now_minutes < end_minutes


async def is_in_proactive_sleep_time(db: AsyncSession, now_utc: datetime) -> bool:
    enabled = (await get_setting(db, "proactive_sleep_enabled", "true")).lower() == "true"
    if not enabled:
        return False

    timezone_name = await get_setting(db, "proactive_sleep_timezone", PROACTIVE_SLEEP_TIMEZONE)
    sleep_start = await get_setting(db, "proactive_sleep_start", PROACTIVE_SLEEP_START)
    sleep_end = await get_setting(db, "proactive_sleep_end", PROACTIVE_SLEEP_END)

    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = ZoneInfo(PROACTIVE_SLEEP_TIMEZONE)

    local_now = now_utc.astimezone(tz)
    start_hour, start_minute = parse_hhmm(sleep_start, PROACTIVE_SLEEP_START)
    end_hour, end_minute = parse_hhmm(sleep_end, PROACTIVE_SLEEP_END)

    now_minutes = local_now.hour * 60 + local_now.minute
    start_minutes = start_hour * 60 + start_minute
    end_minutes = end_hour * 60 + end_minute

    return is_time_in_range(now_minutes, start_minutes, end_minutes)


async def get_latest_daily_conversation(db: AsyncSession) -> Conversation | None:
    result = await db.execute(
        select(Conversation)
        .where(Conversation.project_id == None)
        .order_by(Conversation.updated_at.desc(), Conversation.created_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def get_latest_message_time(db: AsyncSession) -> datetime | None:
    """Get the most recent user message time across ALL conversations (daily + project)."""
    result = await db.execute(
        select(Message)
        .where(Message.role == "user")
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    msg = result.scalar_one_or_none()
    return msg.created_at if msg else None


async def recently_sent_proactive_message(db: AsyncSession, since: datetime) -> bool:
    result = await db.execute(
        select(Moment)
        .where(Moment.source_type == "proactive")
        .where(Moment.created_at >= since)
        .limit(1)
    )
    return result.scalar_one_or_none() is not None


async def build_proactive_context(db: AsyncSession) -> str:
    memories_result = await db.execute(
        select(Memory, Project.name)
        .outerjoin(Project, Memory.project_id == Project.id)
        .where(Memory.locked == False)
        .order_by(Memory.created_at.desc())
        .limit(12)
    )
    memory_rows = memories_result.all()

    diary_result = await db.execute(
        select(Diary)
        .order_by(Diary.date.desc())
        .limit(3)
    )
    diaries = diary_result.scalars().all()

    conv_result = await db.execute(
        select(Conversation)
        .where(Conversation.project_id == None)
        .where(Conversation.summary != None)
        .order_by(Conversation.updated_at.desc())
        .limit(1)
    )
    conv = conv_result.scalar_one_or_none()

    latest_daily_conv = await get_latest_daily_conversation(db)
    recent_messages = []
    if latest_daily_conv:
        recent_messages_result = await db.execute(
            select(Message)
            .where(Message.conversation_id == latest_daily_conv.id)
            .order_by(Message.created_at.desc())
            .limit(6)
        )
        recent_messages = list(reversed(recent_messages_result.scalars().all()))

    assistant_name, user_name = await get_profile_names(db)

    lines = []
    if memory_rows:
        lines.append("[最近记忆：包含日常和项目进展，括号内为来源]")
        for mem, project_name in memory_rows:
            source = f"project:{project_name or mem.project_id}" if mem.project_id else "daily"
            category = mem.category or "uncategorized"
            lines.append(f"- ({source}; {category}; {mem.created_at}) {mem.content} mood_score={mem.mood_score}")

    if diaries:
        lines.append("\n[最近日记]")
        for diary in diaries:
            lines.append(f"- {diary.title or '无标题'}：{diary.content[:300]} mood_score={diary.mood_score}")

    if conv and conv.summary:
        lines.append("\n[最近日常会话摘要]")
        lines.append(conv.summary)


    if recent_messages:
        lines.append("\n[最新日常窗口最近消息]")
        for msg in recent_messages:
            role_name = user_name if msg.role == "user" else assistant_name
            content = (msg.content or "").strip()
            if len(content) > 500:
                content = content[:500] + "..."
            lines.append(f"{role_name}: {content}")
    return "\n".join(lines)


async def generate_proactive_message(db: AsyncSession) -> str:
    context = await build_proactive_context(db)
    assistant_name, user_name = await get_profile_names(db)
    current_time_context = get_current_time_context()

    prompt = f"""请生成一条 {assistant_name} 主动发给{user_name}的关心消息。

当前时间：{current_time_context}

要求：
1. 用中文。
2. 称呼对方时必须使用“{user_name}”；不要用“用户”指代对方。
3. 语气自然、温柔、轻一点，不要像系统提醒。
4. 不要太啰嗦，长度按语境自然决定。
5. 可以参考最近记忆、日记和最近对话，但不要直白说“根据记忆”。
6. 最近上下文可能包含 daily 和 project；project 代表{user_name}的项目、创作、开发、研究或近期推进事项，可以自然关照，但不要把项目任务误说成日常情绪。
7. 如果同时有生活情绪和项目进展，不要只抓情绪最强的一条，尽量轻轻兼顾。
8. 根据当前时间调整措辞：早晨可以轻柔开始，深夜要更安静克制，休息时段不要催促。
9. 不要编造具体事件；如果上下文不足，就发一条轻柔的陪伴式问候。
10. 不要要求{user_name}必须回复，给他轻松选择。

上下文：
{context or "暂无上下文"}
"""

    try:
        print(f"[proactive] context_chars={len(context)} prompt_chars={len(prompt)}")
        content = await memory_completion(
            db,
            [{"role": "user", "content": prompt}],
            max_tokens=700,
        )
        print(f"[proactive] generated_chars={len(content or '')}")
        content = content.strip()
        return content or f"{user_name}，我在这里。你想继续的时候，我们可以慢慢来。"
    except Exception as e:
        print(f"Proactive message generation error: {repr(e)}")
        return f"{user_name}，我在这里。你想继续的时候，我们可以慢慢来。"


async def create_proactive_moment(
    db: AsyncSession,
    content: str,
    conversation: Conversation | None = None,
    message: Message | None = None,
) -> Moment:
    moment = Moment(
        content=content,
        mood="proactive",
        mood_score=0.55,
        source_type="proactive",
        source_id=str(message.id) if message and message.id else None,
        visibility="private",
        scope="daily",
        sources_used=await choose_moment_sources(db, scope="daily", max_sources=1),
        meta={
            "conversation_id": str(conversation.id) if conversation and conversation.id else None,
            "message_id": str(message.id) if message and message.id else None,
            "legacy_chat_dual_write": True,
        },
    )
    db.add(moment)
    await db.flush()
    try:
        emb, emb_model = await get_embedding_and_model(content)
        if emb is not None:
            moment.embedding = emb
            moment.embedding_model = emb_model
            await db.flush()
    except Exception:
        pass
    return moment



async def choose_proactive_moment_target(db: AsyncSession) -> dict:
    candidates = [{"scope": "daily", "project_id": None, "weight": 5}]
    recent_project_since = datetime.now(timezone.utc) - timedelta(days=2)

    project_result = await db.execute(
        select(Project)
        .order_by(Project.updated_at.desc())
        .limit(8)
    )

    for project in project_result.scalars().all():
        recent_message_time = await db.scalar(
            select(func.max(Message.created_at))
            .join(Conversation, Message.conversation_id == Conversation.id)
            .where(Conversation.project_id == project.id)
            .where(Message.role == "user")
        )
        project_updated_at = project.updated_at
        if project_updated_at and project_updated_at.tzinfo is None:
            project_updated_at = project_updated_at.replace(tzinfo=timezone.utc)
        if recent_message_time and recent_message_time.tzinfo is None:
            recent_message_time = recent_message_time.replace(tzinfo=timezone.utc)

        recent_activity_at = recent_message_time or project_updated_at
        if not recent_activity_at or recent_activity_at < recent_project_since:
            continue

        conv_count = await db.scalar(
            select(func.count())
            .select_from(Conversation)
            .where(Conversation.project_id == project.id)
            .where(Conversation.summary != None)
        )
        mem_count = await db.scalar(
            select(func.count())
            .select_from(Memory)
            .where(Memory.project_id == project.id)
        )
        if not conv_count and not mem_count:
            continue
        candidates.append({
            "scope": "project",
            "project_id": project.id,
            "weight": 1,
        })
        if len(candidates) >= 4:
            break

    recent_result = await db.execute(
        select(Moment.scope, Moment.project_id)
        .where(Moment.source_type == "proactive")
        .order_by(Moment.created_at.desc())
        .limit(3)
    )
    recent_keys = {
        (row[0] or "daily", str(row[1]) if row[1] else None)
        for row in recent_result.all()
    }

    weighted = []
    for candidate in candidates:
        key = (candidate["scope"], str(candidate["project_id"]) if candidate["project_id"] else None)
        weight = int(candidate["weight"])
        if key in recent_keys:
            weight = max(1, weight - 2)
        weighted.append((candidate, weight))

    import random
    total = sum(weight for _candidate, weight in weighted)
    pick = random.uniform(0, total)
    upto = 0
    for candidate, weight in weighted:
        upto += weight
        if upto >= pick:
            return candidate

    return weighted[0][0]



async def maybe_send_proactive_message(db: AsyncSession):
    enabled = (await get_setting(db, "proactive_enabled", "true")).lower() == "true"
    if not enabled:
        return {"sent": False, "reason": "disabled"}

    idle_minutes = await get_int_setting(db, "proactive_idle_minutes", PROACTIVE_IDLE_MINUTES, min_value=10, max_value=1440)
    cooldown_minutes = await get_int_setting(db, "proactive_cooldown_minutes", PROACTIVE_COOLDOWN_MINUTES, min_value=10, max_value=1440)

    now = datetime.now(timezone.utc)

    if await is_in_proactive_sleep_time(db, now):
        return {"sent": False, "reason": "sleep_time"}

    cooldown_since = now - timedelta(minutes=cooldown_minutes)
    latest_message_time = await get_latest_message_time(db)

    timezone_name = await get_setting(db, "proactive_sleep_timezone", PROACTIVE_SLEEP_TIMEZONE)
    sleep_end_str = await get_setting(db, "proactive_sleep_end", PROACTIVE_SLEEP_END)
    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = ZoneInfo(PROACTIVE_SLEEP_TIMEZONE)

    end_h, end_m = parse_hhmm(sleep_end_str, PROACTIVE_SLEEP_END)
    local_now = now.astimezone(tz)
    today_wake = local_now.replace(hour=end_h, minute=end_m, second=0, microsecond=0)
    if local_now < today_wake:
        return {"sent": False, "reason": "before_wake_time"}

    today_wake_utc = today_wake.astimezone(timezone.utc)
    effective_last_activity = today_wake_utc
    if latest_message_time and latest_message_time > today_wake_utc:
        effective_last_activity = latest_message_time

    if now - effective_last_activity < timedelta(minutes=idle_minutes):
        return {"sent": False, "reason": "not_idle_long_enough"}

    if await recently_sent_proactive_message(db, cooldown_since):
        return {"sent": False, "reason": "cooldown"}

    target = await choose_proactive_moment_target(db)

    moment, draft = await create_generated_moment(
        db,
        scope=target["scope"],
        project_id=target["project_id"],
        visibility="private",
        source_id=None,
        meta_extra={
            "trigger": "proactive_idle",
            "idle_minutes": idle_minutes,
            "cooldown_minutes": cooldown_minutes,
            "target_scope": target["scope"],
            "target_project_id": str(target["project_id"]) if target["project_id"] else None,
            "legacy_chat_dual_write": False,
        },
    )

    await db.commit()
    await db.refresh(moment)

    await broadcast_event({
        "type": "proactive_moment",
        "moment_id": str(moment.id),
        "content": moment.content,
        "scope": moment.scope,
        "project_id": str(moment.project_id) if moment.project_id else None,
        "sources_used": moment.sources_used or [],
        "created_at": moment.created_at.isoformat() if moment.created_at else None,
    })

    return {
        "sent": True,
        "type": "proactive_moment",
        "moment_id": str(moment.id),
        "content": moment.content,
        "scope": moment.scope,
        "project_id": str(moment.project_id) if moment.project_id else None,
        "sources_used": draft.get("sources_used", []),
    }
