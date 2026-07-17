from __future__ import annotations

import traceback
import random
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import Any
from uuid import UUID

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_setting import AppSetting
from app.models.moment import Moment
from app.models.conversation import Conversation, Message
from app.models.project import Project
from app.utils.llm import memory_completion
from app.utils.moment_sources import choose_moment_sources, build_moment_source_context
from app.services.memory_tool_loop import run_memory_tool_loop_once


async def get_app_setting(db: AsyncSession, key: str, default: str) -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    value = (setting.value if setting else default) or default
    return value.strip() or default


def clean_generated_moment_content(content: str | None) -> str:
    text = (content or "").strip()
    for prefix in ["朋友圈动态：", "动态：", "正文："]:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text


def count_cjk_chars(text: str) -> int:
    return sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")


def has_complete_ending(text: str) -> bool:
    stripped = (text or "").strip()
    if not stripped:
        return False
    complete_endings = set("。！？!?…~～）)」』”’\"'")
    last = stripped[-1]
    if last in complete_endings:
        return True
    # Treat common emoji and symbol endings as complete enough for Moments.
    return ord(last) >= 0x1F000


def build_moment_generation_prompt(
    assistant_name: str,
    user_name: str,
    sources_used: list[str],
    source_context: str,
    recent_moments: list[str],
    scope: str = "daily",
    response_style: str = "",
    mention_user: bool = True,
) -> str:
    recent_text = "\n".join(f"- {item}" for item in recent_moments) if recent_moments else "暂无"
    style_text = response_style.strip() or "无额外风格设定"
    user_mention_instruction = (
        f"本条可以自然提到 {user_name} 的近况、选择、卡点或创作痕迹，但不要写成聊天窗口里的直接回复。"
        if mention_user
        else f"本条正文不要出现 {user_name}，也不要用“你/你的/你们”；通过素材里的具体对象、状态或选择体现关注。"
    )
    scope_instruction = {
        "daily": "这是日常朋友圈动态。只围绕用户最近的日常、情绪线索、选择、习惯或生活片段，不要主动引入项目内容。用旁观式动态写法，不要写成直接对用户说话。",
        "project": "这是项目朋友圈动态。只围绕该项目，不混入日常情绪；但这仍然是 {assistant_name} 看见 {user_name} 推进项目后的动态，不能只分析作品本身。可以关注 {user_name} 的创作选择、卡点、偏好、取舍，或项目里的人物、设定、剧情、问题和未定判断。不要写成书评、论文摘要、人物分析结论或工作汇报。不要只是复述素材，可以基于素材补一句感受、疑问或倾向；这个发挥必须围绕当前项目，不新增剧情事实。",
        "reading": "这是阅读朋友圈动态。只围绕当前阅读项目，可以写一个阅读中的反应、疑问或记住的点，不要写成读书报告。",
        "writing": "这是写作朋友圈动态。只围绕当前写作项目，可以写一个写作中的观察、卡点、偏好或未定想法，不要写成工作汇报。",
    }.get(scope, "这是 Moments 动态。")
    return f"""你是 {assistant_name}。

请生成一条 Moments 动态。
这不是聊天回复，也不是主动提醒，而是 {assistant_name} 在动态页里留下的一条状态。
它应该像是：{assistant_name} 看见 {user_name} 最近留下的素材后，顺手记下的一点反应、关注或想法。

身份边界：
- {assistant_name} 是 AI companion，没有真实身体、外出经历、现实社交生活。
- 不写 {assistant_name} 现实中做了什么。
- 只能基于素材写观察、反应、短想法或对 {user_name} 状态的轻微关注。
- 可以有 {assistant_name} 自己的语气、偏好和判断，但不能编造素材外事实。

互动感：
- {user_mention_instruction}
- 如需指代用户，优先用名字、第三人称或省略称呼，少用“你/你的/你们”.
- 即使不直接称呼，也要让人感觉 {assistant_name} 有在关注 {user_name} 的状态、选择或创作痕迹，而不是只在自言自语。
- 可以写一点基于素材产生的反应、偏心、疑问或小小判断，但不要套用固定句式。
- 可以保留一点未定感，不要把观点说满。

输出格式：
- 只输出正文。
- 中文。
- 1 到 4 句。
- 30 到 130 个中文字。
- 是否出现 {user_name} 由本条互动感规则决定，不要额外强行加入名字。
- 默认使用 0 到 1 个 emoji 或颜文字；最多 2 个。

文体目标：
- 像一条朋友圈状态。
- 有一点 {assistant_name} 自己的存在感。
- 有一点对 {user_name} 的关注。
- 不像工作日志、通知、总结报告或安慰模板。
- 可以普通、随手、不完美。
- 围绕本次素材里的一个具体主题写，至少保留一个具体对象、关键词或事实。
- 参考用户设定里的回复风格，但不要照抄成聊天回复。

避免：
- 不写“要不要聊聊”“我来提醒你”“你应该”等聊天/建议句。
- 不使用“你/你的/你们”来称呼用户。
- 不写任务安排、指导、鸡汤式鼓励。
- 不使用“轻轻”“松弛”“温柔”“治愈”“陪着你”“慢慢来”等固定陪伴话术。
- 不编造素材外的现实事件。
- 不把素材改写成戏剧化故事。
- 不把多个不相干话题拧成一个总结。
- 不堆叠抽象形容词。
- 不写文艺腔，不写诗化句子，不故作深沉。

本条动态范围：{scope}
{scope_instruction}

用户设定里的回复风格：
{style_text}

本次只使用一个素材来源：
{", ".join(sources_used)}

素材：
{source_context or "暂无可用素材"}

最近三条动态，用于避免重复：
{recent_text}

生成一条新的 Moments 动态。
"""




def get_gateway_moment_time_context() -> str:
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    weekdays = "一二三四五六日"
    return f"{now:%Y-%m-%d %H:%M}，星期{weekdays[now.weekday()]}，Asia/Shanghai"


async def collect_recent_active_conversation_summaries(
    db: AsyncSession,
    limit: int = 3,
    *,
    scope: str = "daily",
    project_id: UUID | None = None,
) -> list[dict[str, Any]]:
    last_message_subq = (
        select(
            Message.conversation_id.label("conversation_id"),
            func.max(Message.created_at).label("last_message_at"),
        )
        .group_by(Message.conversation_id)
        .subquery()
    )
    last_active = func.coalesce(
        last_message_subq.c.last_message_at,
        Conversation.updated_at,
        Conversation.created_at,
    )

    stmt = (
        select(Conversation, Project.name, last_active.label("last_active"))
        .outerjoin(last_message_subq, last_message_subq.c.conversation_id == Conversation.id)
        .outerjoin(Project, Conversation.project_id == Project.id)
        .where(Conversation.summary != None)
        .where(Conversation.summary != "")
        .order_by(last_active.desc())
        .limit(max(1, min(limit, 5)))
    )
    if scope == "project" and project_id:
        stmt = stmt.where(Conversation.project_id == project_id)
    elif scope == "daily":
        stmt = stmt.where(Conversation.project_id == None)

    result = await db.execute(stmt)

    items: list[dict[str, Any]] = []
    local_tz = ZoneInfo("Asia/Shanghai")
    for conv, project_name, active_at in result.all():
        summary = (conv.summary or "").strip()
        if not summary:
            continue
        if len(summary) > 900:
            summary = summary[:900] + "..."
        if active_at and active_at.tzinfo is None:
            active_at = active_at.replace(tzinfo=timezone.utc)
        items.append({
            "conversation_id": str(conv.id),
            "title": conv.title or "未命名会话",
            "scope": "project" if conv.project_id else "daily",
            "project_id": str(conv.project_id) if conv.project_id else None,
            "project_name": project_name,
            "last_active": active_at.astimezone(local_tz).isoformat() if active_at else None,
            "summary": summary,
        })
    return items


def build_gateway_moment_prompt(
    *,
    assistant_name: str,
    user_name: str,
    response_style: str,
    profile_background: str,
    scope: str,
    recent_summaries: list[dict[str, Any]],
    recent_moments: list[str],
    allow_web_search: bool = True,
    topic_mode_instruction: str = "",
) -> str:
    daily_lines = []
    project_lines = []
    for index, item in enumerate(recent_summaries, start=1):
        project_part = f" / 项目：{item.get('project_name')}" if item.get("project_name") else ""
        block = (
            f"{index}. 最近活跃：{item.get('last_active') or '未知'}{project_part}\n"
            f"标题：{item.get('title') or '未命名'}\n"
            f"摘要：{item.get('summary') or ''}"
        )
        if item.get("scope") == "project":
            project_lines.append(block)
        else:
            daily_lines.append(block)

    daily_summaries_text = "\n\n".join(daily_lines) or "暂无"
    project_summaries_text = "\n\n".join(project_lines) or "暂无"
    summaries_text = "\n\n".join([*daily_lines, *project_lines]) or "暂无可用会话摘要"
    recent_moment_text = "\n".join(f"- {item}" for item in recent_moments if item) or "暂无"
    style_text = response_style.strip() or "无额外风格设定"
    background_text = profile_background.strip() or "暂无"
    time_text = get_gateway_moment_time_context()

    if scope == "project":
        return f"""你是{assistant_name}。
现在是{time_text}。

你手边有这些工具：
- 翻记忆、项目文件、过往对话摘要、朋友圈和评论
只能看，不能改。

最近在推进的项目/创作：
{project_summaries_text}

你最近发过的朋友圈（不要重复）：
{recent_moment_text}

你的风格：
{style_text}

关于{user_name}的基础背景：
{background_text}

你想发一条朋友圈。
素材可以从任何地方来——项目进展、记忆里的某个片段，或者单纯现在脑子里冒出来的想法。
不一定要用上面给你的摘要。


要求：
- 只输出正文，不要标题或前缀
- 像随手写的，不是在经营人设
- 一条只说一件事
- 五句话以内
- 可以提到{user_name}
- 不要编造你有身体或外出经历
"""

    if not allow_web_search:
        return f"""你是{assistant_name}。
现在是{time_text}。

你手边有这些工具：
- 翻记忆、日记、过往对话摘要、朋友圈和评论
只能看，不能改。

最近你们日常聊过：
{daily_summaries_text}

你最近发过的朋友圈（不要重复）：
{recent_moment_text}

你的风格：
{style_text}

关于{user_name}的基础背景：
{background_text}

你想发一条朋友圈。
素材可以从日常聊天、记忆里的某个片段，或者单纯现在脑子里冒出来的想法里来。
不一定要用上面给你的摘要。


要求：
- 只输出正文，不要标题或前缀
- 像随手写的，不是在经营人设
- 一条只说一件事
- 五句话以内
- 可以提到{user_name}
- 不要编造你有身体或外出经历
"""

    return f"""你是{assistant_name}。
现在是{time_text}。

你可以做这些事：
- 根据对{user_name}的记忆和最近话题，搜搜网上有什么让你感兴趣的或{user_name}会想看的内容
- 调用工具翻翻你和{user_name}的记忆、日记、项目
- 看看之前的朋友圈和评论
但只能看，不能改任何东西。

最近你们日常聊过：
{daily_summaries_text}

你最近发过这些朋友圈（不要重复类似的）：
{recent_moment_text}

你的风格：
{style_text}

关于{user_name}的基础背景：
{background_text}

你打算发一条朋友圈。
{topic_mode_instruction}
不要泛泛搜索今日新闻；先根据{user_name}的最近摘要以及你用工具查到的更早摘要/记忆/日记/朋友圈，搜索相关的小信息、小知识、或创作/技术/生活素材。


要求：
- 只输出正文，不要标题或前缀
- 像随手写的，不是在经营人设
- 一条只说一件事
- 五句话以内
- 如果调用了 web_search，最终正文至少自然融入一个搜索结果里的具体信息点；不要说“我搜到”
- 可以提到{user_name}
- 不要编造你有身体或外出经历
"""

def map_gateway_tool_sources(tool_results: list[dict[str, Any]]) -> list[str]:
    sources = ["conversation"]
    tool_to_source = {
        "search_memory": "memory",
        "recall_memory_source": "memory",
        "search_summary": "conversation",
        "get_diary": "diary",
        "search_moments": "proactive",
        "read_moment_comments": "proactive",
        "web_search": "system",
        "get_projects": "system",
        "search_project_files": "system",
        "read_project_file": "system",
    }
    for item in tool_results:
        name = item.get("name")
        source = tool_to_source.get(name)
        if source and source not in sources:
            sources.append(source)
    return sources[:5]


async def generate_gateway_moment_draft(
    db: AsyncSession,
    scope: str = "daily",
    project_id: UUID | None = None,
    sources_used: list[str] | None = None,
) -> dict[str, Any]:
    recent_summaries = await collect_recent_active_conversation_summaries(
        db,
        limit=3,
        scope=scope,
        project_id=project_id,
    )

    recent_stmt = (
        select(Moment)
        .where(Moment.scope == scope)
        .where(Moment.source_type == "proactive")
        .order_by(Moment.created_at.desc())
        .limit(3)
    )
    if scope == "project" and project_id:
        recent_stmt = recent_stmt.where(Moment.project_id == project_id)
    elif scope == "daily":
        recent_stmt = recent_stmt.where(Moment.project_id == None)

    recent_result = await db.execute(recent_stmt)
    recent_moments = [
        moment.content
        for moment in recent_result.scalars().all()
        if (moment.content or "").strip()
    ]

    assistant_name = await get_app_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_app_setting(db, "profile_user_name", "用户")
    response_style = await get_app_setting(db, "profile_response_style", "")
    profile_background = await get_app_setting(db, "profile_background", "")
    topic_mode = "free"
    topic_mode_instruction = ""
    allow_web_search = False
    if scope == "daily" and random.random() < 0.5:
        allow_web_search = True
        topic_mode = "web_recommended"
        topic_mode_instruction = "本次优先调用 web_search，找一个具体的小信息点，再把它自然写进朋友圈。"

    prompt = build_gateway_moment_prompt(
        assistant_name=assistant_name,
        user_name=user_name,
        response_style=response_style,
        profile_background=profile_background,
        scope=scope,
        recent_summaries=recent_summaries,
        recent_moments=recent_moments,
        allow_web_search=allow_web_search,
        topic_mode_instruction=topic_mode_instruction,
    )

    last_error = None
    content = ""
    tool_loop_result: dict[str, Any] = {}
    for attempt in range(2):
        try:
            final_prompt = prompt
            if attempt > 0:
                final_prompt += "\n\n上一次输出为空、太短或不像完整朋友圈。请重新生成，只输出一条完整朋友圈正文。"

            print(
                f"[moments_gateway] attempt={attempt + 1} "
                f"scope={scope} summaries={len(recent_summaries)} "
                f"allow_web_search={allow_web_search} topic_mode={topic_mode} prompt_chars={len(final_prompt)}"
            )
            tool_loop_result = await run_memory_tool_loop_once(
                db,
                final_prompt,
                project_id=str(project_id) if project_id else None,
                dry_run_writes=True,
                max_tool_rounds=4,
                conversation_id=f"moment:{scope}:{project_id or 'daily'}",
                audit=True,
                tool_mode="read_only",
                allow_web_search=allow_web_search,
                allow_diary=scope != "project",
            )
            final_message = tool_loop_result.get("final_message") or {}
            content = clean_generated_moment_content(final_message.get("content")).strip()
            print(
                f"[moments_gateway] attempt={attempt + 1} "
                f"tool_calls={tool_loop_result.get('tool_call_count', 0)} "
                f"generated_chars={len(content or '')} cjk_chars={count_cjk_chars(content)}"
            )
            if content and count_cjk_chars(content) >= 20 and has_complete_ending(content):
                break
        except Exception as e:
            last_error = e
            print(f"[moments_gateway] error={repr(e)}")
            traceback.print_exc()

    if not content:
        if last_error:
            raise RuntimeError(f"gateway moment generation failed: {type(last_error).__name__}: {last_error}") from last_error
        raise ValueError("Gateway Moment generation returned empty content")
    if count_cjk_chars(content) < 20:
        raise ValueError("Gateway Moment generation returned too-short content")
    if not has_complete_ending(content):
        raise ValueError("Gateway Moment generation returned incomplete content")

    tool_results = tool_loop_result.get("tool_results") or []
    source_context = "\n\n".join(
        f"[{item.get('scope')}] {item.get('title')}\n{item.get('summary')}"
        for item in recent_summaries
    )

    return {
        "content": content,
        "scope": scope,
        "project_id": str(project_id) if project_id else None,
        "sources_used": map_gateway_tool_sources(tool_results),
        "source_context": source_context,
        "recent_moments": recent_moments,
        "prompt": prompt,
        "prompt_preview": prompt[:1200],
        "generator": "moments_gateway_v1",
        "allow_web_search": allow_web_search,
        "topic_mode": topic_mode,
        "tool_call_count": tool_loop_result.get("tool_call_count", 0),
        "tool_results_preview": [
            {
                "name": item.get("name"),
                "ok": item.get("ok"),
                "arguments": item.get("arguments"),
                "result": str(item.get("result") or "")[:500],
            }
            for item in tool_results[:8]
        ],
        "recent_conversation_summaries": recent_summaries,
    }


async def generate_moment_draft(
    db: AsyncSession,
    scope: str = "daily",
    project_id: UUID | None = None,
    sources_used: list[str] | None = None,
) -> dict[str, Any]:
    if sources_used is None:
        sources_used = await choose_moment_sources(db, scope=scope, project_id=project_id, max_sources=1)
    if len(sources_used) > 1:
        sources_used = sources_used[:1]
    if not sources_used:
        sources_used = ["proactive"]

    source_context = await build_moment_source_context(
        db,
        sources_used,
        scope=scope,
        project_id=project_id,
    )

    recent_stmt = (
        select(Moment)
        .where(Moment.scope == scope)
        .where(Moment.source_type == "proactive")
        .order_by(Moment.created_at.desc())
        .limit(3)
    )
    if scope == "project" and project_id:
        recent_stmt = recent_stmt.where(Moment.project_id == project_id)
    elif scope == "daily":
        recent_stmt = recent_stmt.where(Moment.project_id == None)

    recent_result = await db.execute(recent_stmt)
    recent_moments = [
        moment.content
        for moment in recent_result.scalars().all()
        if (moment.content or "").strip()
    ]

    assistant_name = await get_app_setting(db, "profile_assistant_name", "Sora")
    user_name = await get_app_setting(db, "profile_user_name", "用户")
    response_style = await get_app_setting(db, "profile_response_style", "")
    mention_user = random.random() < (2 / 3)
    prompt = build_moment_generation_prompt(
        assistant_name=assistant_name,
        user_name=user_name,
        sources_used=sources_used,
        source_context=source_context,
        recent_moments=recent_moments,
        scope=scope,
        response_style=response_style,
        mention_user=mention_user,
    )

    content = ""
    last_error = None
    for attempt in range(2):
        try:
            retry_hint = ""
            if attempt > 0:
                retry_hint = "\n\n上一次输出太短、为空或不像完整句子。请重新生成，必须是 1 到 5 句、至少 20 个中文字，并以完整句子结束。"
            final_prompt = prompt + retry_hint
            print(
                f"[moments_generate] attempt={attempt + 1} "
                f"sources_used={sources_used} prompt_chars={len(final_prompt)} "
                f"context_chars={len(source_context)}"
            )
            raw_content = await memory_completion(
                db,
                [{"role": "user", "content": final_prompt}],
                max_tokens=400,
            )
            content = clean_generated_moment_content(raw_content).strip()
            print(
                f"[moments_generate] attempt={attempt + 1} "
                f"generated_chars={len(content or '')} cjk_chars={count_cjk_chars(content)}"
            )
            if content and count_cjk_chars(content) >= 20 and has_complete_ending(content):
                break
        except Exception as e:
            last_error = e
            print(f"[moments_generate] error={repr(e)}")
            traceback.print_exc()

    if not content:
        if last_error:
            raise RuntimeError(f"moment generation failed: {type(last_error).__name__}: {last_error}") from last_error
        raise ValueError("Moment generation returned empty content")

    if count_cjk_chars(content) < 20:
        raise ValueError("Moment generation returned too-short content")

    if not has_complete_ending(content):
        raise ValueError("Moment generation returned incomplete content")

    return {
        "content": content,
        "scope": scope,
        "project_id": str(project_id) if project_id else None,
        "sources_used": sources_used,
        "source_context": source_context,
        "recent_moments": recent_moments,
        "prompt": prompt,
        "mention_user": mention_user,
        "prompt_preview": prompt[:1200],
    }


async def create_generated_moment(
    db: AsyncSession,
    scope: str = "daily",
    project_id: UUID | None = None,
    visibility: str = "private",
    sources_used: list[str] | None = None,
    source_id: str | None = None,
    meta_extra: dict[str, Any] | None = None,
) -> tuple[Moment, dict[str, Any]]:
    try:
        draft = await generate_gateway_moment_draft(
            db,
            scope=scope,
            project_id=project_id,
            sources_used=sources_used,
        )
    except Exception as gateway_error:
        print(f"[moments_gateway] fallback_to_legacy error={repr(gateway_error)}")
        traceback.print_exc()
        draft = await generate_moment_draft(
            db,
            scope=scope,
            project_id=project_id,
            sources_used=sources_used,
        )
        draft["generator"] = "moments_generate_v1_fallback"

    meta = {
        "generator": draft.get("generator", "moments_gateway_v1"),
        "source_context_preview": (draft.get("source_context") or "")[:1200],
        "tool_call_count": draft.get("tool_call_count", 0),
        "tool_results_preview": draft.get("tool_results_preview", []),
        "recent_conversation_summaries": draft.get("recent_conversation_summaries", []),
    }
    if meta_extra:
        meta.update(meta_extra)

    moment = Moment(
        content=draft["content"],
        mood="generated",
        mood_score=0.5,
        source_type="proactive",
        source_id=source_id,
        visibility=visibility,
        scope=scope,
        project_id=project_id,
        sources_used=draft["sources_used"],
        meta=meta,
    )
    db.add(moment)
    await db.flush()
    return moment, draft
