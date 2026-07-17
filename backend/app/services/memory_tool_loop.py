import html
import ipaddress
import json
import re
import socket
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.mcp_servers.memory_server import mcp
from app.models.app_setting import AppSetting
from app.utils.llm import get_chat_config


TOOL_AUDIT_LOG_PATH = Path("data/memory_tool_calls.jsonl")
TOOL_AUDIT_MAX_BYTES = 5 * 1024 * 1024
TOOL_AUDIT_BACKUP_COUNT = 3
TOOL_AUDIT_SAFE_ARGUMENT_KEYS = {
    "project_id", "conversation_id", "memory_id", "source_id", "moment_id",
    "file_id", "parent_page_id", "limit", "max_results", "max_chars",
    "start_date", "end_date", "scope", "author", "entry_type", "category",
    "mood_score", "dry_run", "overwrite", "save_to_project", "is_pinned",
    "detail", "include_files", "search_depth",
}


def _rotate_tool_audit_if_needed() -> None:
    if not TOOL_AUDIT_LOG_PATH.exists() or TOOL_AUDIT_LOG_PATH.stat().st_size < TOOL_AUDIT_MAX_BYTES:
        return
    oldest = TOOL_AUDIT_LOG_PATH.with_suffix(
        TOOL_AUDIT_LOG_PATH.suffix + f".{TOOL_AUDIT_BACKUP_COUNT}"
    )
    oldest.unlink(missing_ok=True)
    for index in range(TOOL_AUDIT_BACKUP_COUNT - 1, 0, -1):
        source = TOOL_AUDIT_LOG_PATH.with_suffix(TOOL_AUDIT_LOG_PATH.suffix + f".{index}")
        target = TOOL_AUDIT_LOG_PATH.with_suffix(TOOL_AUDIT_LOG_PATH.suffix + f".{index + 1}")
        if source.exists():
            source.replace(target)
    TOOL_AUDIT_LOG_PATH.replace(
        TOOL_AUDIT_LOG_PATH.with_suffix(TOOL_AUDIT_LOG_PATH.suffix + ".1")
    )


def _redact_tool_audit_arguments(arguments: dict[str, Any]) -> dict[str, Any]:
    redacted: dict[str, Any] = {}
    for key, value in arguments.items():
        if key in TOOL_AUDIT_SAFE_ARGUMENT_KEYS:
            redacted[key] = value
        elif value is None:
            redacted[key] = None
        else:
            redacted[key] = f"<redacted:{len(str(value))}>"
    return redacted


def _tool_audit_result_meta(content: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"chars": len(content or "")}
    try:
        parsed = json.loads(content or "{}")
    except Exception:
        return meta
    if isinstance(parsed, dict):
        meta["keys"] = sorted(str(key) for key in parsed.keys())[:20]
        if "count" in parsed:
            meta["count"] = parsed.get("count")
        if "ok" in parsed:
            meta["ok"] = parsed.get("ok")
        if "error" in parsed:
            meta["error"] = parsed.get("error")
    return meta


def _append_tool_audit(event: dict[str, Any]) -> None:
    try:
        TOOL_AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        _rotate_tool_audit_if_needed()
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            **event,
        }
        with TOOL_AUDIT_LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        TOOL_AUDIT_LOG_PATH.chmod(0o600)
    except Exception as exc:
        print(f"memory tool audit write failed: {exc}")


# ─── Tool exposure policy ───────────────────────────────────────────
#
# READ_ONLY_CHAT_TOOL_NAMES: tools that may appear in live chat.
#
# Live chat exposes all read-only tools. Daily conversations use stricter
# project-file tool descriptions so the model must resolve a real project_id
# with get_projects before searching or reading project files.
#
# Legacy tool names are kept only for run_memory_tool_loop_once compatibility.

READ_ONLY_CHAT_TOOL_NAMES = {
    "get_daily_signals",
    "search_memory",
    "recall_memory_source",
    "save_memory",
    "search_summary",
    "summarize_conversation",
    "get_diary",
    "get_projects",
    "search_project_files",
    "read_project_file",
    "search_moments",
    "read_moment_comments",
    "web_search",
    "web_fetch",
    "create_moment",
    "list_books",
    "search_annotations",
}

OPTIONAL_WRITE_CHAT_TOOL_NAMES = {
    "create_file",
    "ask_choice",
    "add_annotation",
}

MOMENT_READ_ONLY_TOOL_NAMES = {
    "get_daily_signals",
    "search_memory",
    "recall_memory_source",
    "search_summary",
    "get_diary",
    "get_projects",
    "search_project_files",
    "read_project_file",
    "search_moments",
    "read_moment_comments",
    "web_search",
    "web_fetch",
}

# Project-only tools are still hidden from non-chat read-only helper flows.
PROJECT_ONLY_TOOL_NAMES = {
    "search_project_files",
    "read_project_file",
}

# Co-reading tool names — used by conversations.py to bypass generic compact/format
# and to exempt these from edit/regen double-post of tool_status/timeline nodes.
COREADING_TOOL_NAMES = {
    "list_books",
    "search_annotations",
    "add_annotation",
}


# ─── ⑩ 工具抽屉分层（2026-07-16） ────────────────────────────────────
# DEFAULT: 常驻聊天流的工具（每次都在 tool list 里）
# DRAWER: 抽屉里的工具（默认不在 tool list，Sora 调 search_tools 搜出后下轮暴露）
# 项目对话时 search_project_files / read_project_file 由 build 从抽屉取出常驻。
# create_file 走 allow_create_file 开关，不进抽屉。
DEFAULT_STREAMING_TOOLS = {
    "search_memory",
    "save_memory",
    "ask_choice",
    "recall_memory_source",
    "search_summary",
    "web_search",
    "web_fetch",
    "get_diary",
    "get_daily_signals",
    "search_tools",
}

DRAWER_STREAMING_TOOLS = {
    "summarize_conversation",
    "create_moment",
    "search_moments",
    "read_moment_comments",
    "list_books",
    "search_annotations",
    "add_annotation",
    "get_projects",
    "search_project_files",
    "read_project_file",
}

# 抽屉工具 → 触发关键词（中英文双向子串匹配）
DRAWER_KEYWORDS: dict[str, list[str]] = {
    "summarize_conversation": ["摘要", "跨窗口摘要", "生成摘要", "总结对话", "summary"],
    "create_moment": ["发朋友圈", "朋友圈", "发表", "moment"],
    "search_moments": ["搜朋友圈", "朋友圈", "找朋友圈"],
    "read_moment_comments": ["朋友圈评论", "读评论", "评论", "comments"],
    "list_books": ["书架", "在读", "书", "bookshelf"],
    "search_annotations": ["搜划线", "查划线", "找划线", "批注", "highlight"],
    "add_annotation": ["划线", "加划线", "在书上", "批注", "annotation"],
    "get_projects": ["项目", "列项目", "所有项目", "projects"],
    "search_project_files": ["项目文件", "搜项目", "搜文件"],
    "read_project_file": ["读项目文件", "读文件", "read file"],
}

# 项目对话下不进抽屉的工具（已常驻在 tool list 里，搜出来无意义）
_DRAWER_HIDDEN_IN_PROJECT = {"search_project_files", "read_project_file"}


SEARCH_TOOLS_DESCRIPTION_DAILY = (
    "Sora 的工具抽屉入口。当你意识到当前需要一个 tool 列表里没暴露的能力时，用关键词搜出来，下一轮就能调用。"
    "\n\n抽屉里的能力：\n"
    "- 生成跨窗口摘要\n"
    "- 发朋友圈\n"
    "- 搜索朋友圈\n"
    "- 读朋友圈评论\n"
    "- 查看书架/在读的书\n"
    "- 搜索书里已有的划线批注\n"
    "- 在书上划线加批注\n"
    "- 列出项目\n"
    "- 搜索项目文件\n"
    "- 读取项目文件\n\n"
    "keyword 参数是你想做的事的简短中文描述，例如\"划线\"、\"读朋友圈评论\"、\"查项目文件\"、\"生成摘要\"。"
)

SEARCH_TOOLS_DESCRIPTION_PROJECT = (
    "Sora 的工具抽屉入口。当你意识到当前需要一个 tool 列表里没暴露的能力时，用关键词搜出来，下一轮就能调用。"
    "\n\n抽屉里的能力：\n"
    "- 生成跨窗口摘要\n"
    "- 发朋友圈\n"
    "- 搜索朋友圈\n"
    "- 读朋友圈评论\n"
    "- 查看书架/在读的书\n"
    "- 搜索书里已有的划线批注\n"
    "- 在书上划线加批注\n"
    "- 列出项目\n\n"
    "keyword 参数是你想做的事的简短中文描述，例如\"划线\"、\"读朋友圈评论\"、\"生成摘要\"、\"列项目\"。"
)

# system prompt 补丁（在 conversations.py 里 has_project 分岔追加）
SEARCH_TOOLS_SYSTEM_HINT_DAILY = (
    "[工具抽屉]你有一个工具抽屉 search_tools——常驻工具外的能力"
    "（生成跨窗口摘要、发朋友圈、搜朋友圈、读朋友圈评论、查看书架、搜书上的划线、"
    "在书上划线加批注、列项目、搜项目文件、读项目文件）都在里面。"
    "当你意识到需要一个当前没暴露的能力时用它搜出来，命中的工具下一轮就能调用。"
)

SEARCH_TOOLS_SYSTEM_HINT_PROJECT = (
    "[工具抽屉]你有一个工具抽屉 search_tools——常驻工具外的能力"
    "（生成跨窗口摘要、发朋友圈、搜朋友圈、读朋友圈评论、查看书架、搜书上的划线、"
    "在书上划线加批注、列项目）都在里面。"
    "当你意识到需要一个当前没暴露的能力时用它搜出来，命中的工具下一轮就能调用。"
)


# ─── Tool definitions ───────────────────────────────────────────────

MEMORY_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "当背景信息可能有帮助时，搜索 Sora 的长期记忆：用户偏好、过往事实、已记住的细节、项目上下文、长期计划、阅读/思考兴趣、反复出现的关切，或模型不确定是否需要旧上下文时使用。硬规则：如果回答依赖当前对话里不可见的私人/用户历史，必须先调用本工具确认；不要凭印象编造。查询词要聚焦；每次返回少量结果，不够时可以换关键词再查。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。用户询问特定日期或日期范围的记忆时使用。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。单日查询时与 start_date 相同。"},
                    "limit": {"type": "integer", "default": 6, "minimum": 1, "maximum": 6},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_memory_source",
            "description": "回溯记忆的原始对话上下文。当 search_memory 返回的记忆摘要不足以支撑准确回答时，用本工具查看记忆产生时的原始对话：引用原文、前后文、对话摘要。硬规则：如果回答需要记忆的具体细节、原话措辞、产生场景、时间背景，或多条记忆之间存在冲突需要判断哪条更准确，必须先调用本工具确认；不要把记忆摘要当成用户原话。两级机制：低级记忆（原始记忆）直接返回完整原文上下文；整合记忆（由多条合并而来）第一次只返回轻量来源目录（含 source_id 和对话摘要），需要展开某条具体来源时，用返回的 source_id 加 detail=true 再调用一次。可以在 search_memory 之后主动调用，不必等用户要求。",
            "parameters": {
                "type": "object",
                "properties": {
                    "memory_id": {"type": ["string", "null"], "default": None, "description": "Memory id returned by search_memory."},
                    "source_id": {"type": ["string", "null"], "default": None, "description": "Specific source id returned by an earlier recall."},
                    "query": {"type": ["string", "null"], "default": None, "description": "Focused query to search memories first, then recall their source context."},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "limit": {"type": "integer", "default": 3, "minimum": 1, "maximum": 6},
                    "detail": {"type": "boolean", "default": False, "description": "Set true to expand a source directory item into full context_before/context_after/context_text."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": "读取用户提供的公开网页 URL，返回标题、正文和来源链接。当用户直接给出 http/https 链接，或 web_search 后需要打开具体网页时使用。不要用于 localhost 或私有内网地址。",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Public http/https URL to read."},
                    "max_chars": {"type": "integer", "default": 6000, "minimum": 500, "maximum": 12000},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_summary",
            "description": "仅当用户明确要求接上前几个窗口、旧聊天、跨窗口上下文或会话摘要时，搜索最近会话摘要。硬规则：如果用户询问旧窗口/旧对话，而所需事实不在当前对话中，回答前必须调用本工具；不要编造旧窗口内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。用户询问特定日期或日期范围的旧会话摘要时使用。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。单日查询时与 start_date 相同。"},
                    "limit": {"type": "integer", "default": 4, "minimum": 1, "maximum": 4},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "summarize_conversation",
            "description": (
                "立刻为当前对话生成跨窗口衔接摘要，并覆盖这个对话已有的前一个摘要。"
                "严格限制：只有当用户明确要求“总结这个对话/生成摘要/更新摘要/覆盖摘要/保存当前窗口摘要/给下个窗口衔接”时才调用。"
                "不要因为普通回答、普通内容总结、一般寒暄、模型自己想整理上下文、或用户没有明确要求写入会话摘要而调用。"
                "调用后会真实写入数据库并覆盖旧摘要；不要重复调用。conversation_id 通常留空，后端会填入当前对话。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "conversation_id": {
                        "type": ["string", "null"],
                        "default": None,
                        "description": "通常留空；后端会使用当前对话 id。",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_diary",
            "description": "仅当用户明确询问日记、日志、日/周/月记录，或要求回顾昨天、本周、上周、本月、心情、状态、个人记录时，读取 Sora 的日记。硬规则：遇到日记/日志/日期记录问题，除非当前对话已经可见精确日记正文，否则回答前必须调用本工具；不要猜测日记内容。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": ["string", "null"], "default": None},
                    "entry_type": {"type": ["string", "null"], "enum": ["daily", "weekly", "monthly", None], "default": None, "description": "日记/昨天/今天用 daily；周记/本周/上周用 weekly；月记/本月/上月用 monthly。"},
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。用户询问特定日记日期时使用。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。单日查询时与 start_date 相同。"},
                    "limit": {"type": "integer", "default": 4, "minimum": 1, "maximum": 4},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_daily_signals",
            "description": "只读：读取 Console（生活面板）的每日真实数据——屏幕/各 App 使用时长、手机解锁次数、睡眠、步数、活动时长、静息心率、天气与穿衣建议。当用户聊到累/困/没睡好、最近老玩手机/手机瘾/用了多久、走了多少步/运动、心率/身体状态、今天冷不冷/天气/穿什么，或任何与其现实作息、身体、天气相关且当前对话看不到具体数字的话题时，应主动调用本工具拿真实数据来贴心回应，不要空泛安慰或凭空猜数字。不传日期默认返回最近几天。",
            "parameters": {
                "type": "object",
                "properties": {
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。查某天或某段的起始日。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。某段的结束日；查单天可与 start_date 相同或省略。"},
                    "limit": {"type": "integer", "default": 3, "minimum": 1, "maximum": 31, "description": "不传日期时返回最近几天，默认 3。"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_projects",
            "description": "只读：列出现有 Sora 项目，或查看某个项目的基础上下文与上传文件列表。仅当用户明确询问现有项目、项目列表、项目名称、该用哪个项目、或某项目里的文件/上下文时使用。硬规则：如果用户询问有哪些项目/文件，而当前对话不可见，回答前必须调用本工具。不要通过本工具承诺创建项目或上传文件。",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": ["string", "null"], "default": None},
                    "query": {"type": ["string", "null"], "default": None},
                    "include_files": {"type": "boolean", "default": True},
                    "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_project_files",
            "description": "当用户询问的信息可能在已上传的项目文件中、但具体文件不确定时，语义搜索项目文件片段。硬规则：涉及项目文件事实、章节、设定、角色细节、原文、续写依据，且当前对话不可见时，回答前必须调用本工具；不要编造文件内容。这是第一步：如果用户要读完整文件、总结完整上下文、依据文件续写，或片段不足，再用返回的 file_id 调用 read_project_file。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "limit": {"type": "integer", "default": 6, "minimum": 1, "maximum": 10},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_project_file",
            "description": "读取完整的已上传项目文件。通常在 search_project_files 返回相关 file_id 后使用，尤其是用户要求完整阅读、详细总结、续写、改写或需要完整上下文时。硬规则：只要需要完整项目文件上下文且有真实 file_id，回答前必须调用本工具；没有调用就不要声称读过文件。优先使用 file_id，而不是 filename。",
            "parameters": {
                "type": "object",
                "properties": {
                    "file_id": {"type": ["string", "null"], "default": None},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "filename": {"type": ["string", "null"], "default": None},
                    "max_chars": {"type": "integer", "default": 0, "minimum": 0, "maximum": 500000, "description": "兼容字段；后端会返回完整原始文件文本。"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_moments",
            "description": "只读：搜索 Sora 和用户的私人朋友圈动态。这个朋友圈只有 Sora 和用户两个人，没有其他好友或公开观众。硬规则：遇到朋友圈/动态问题，除非当前对话已经可见精确动态内容，否则回答前必须调用本工具；不要编造动态。用户询问朋友圈发过/分享过什么时，优先用本工具而不是长期记忆。动态可能由用户手动发布（source_type=manual），也可能由助手主动发布（source_type=proactive）；不要默认每条都是用户发的。用户询问是谁发的时，用户/手动发布用 author='user'，助手/主动发布用 author='assistant'。如果评论、评论区、回复可能重要，根据返回的 comment_count 和 next_tool，用返回的 moment_id 调用 read_moment_comments 后再回答。不要通过本工具创建、编辑、点赞或回复。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": ["string", "null"], "default": None},
                    "scope": {"type": ["string", "null"], "enum": ["daily", "project", "reading", "writing", "system", None], "default": None, "description": "只按 Moment 范围过滤。最近/全部动态请留空，不要把 recent 或 all 当作 scope。"},
                    "project_id": {"type": ["string", "null"], "default": None},
                    "author": {"type": ["string", "null"], "enum": ["user", "assistant", "manual", "proactive", None], "default": None, "description": "按作者/来源过滤：user/manual 表示用户手动发的；assistant/proactive 表示助手主动发的。"},
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。用户询问特定日期或日期范围的朋友圈动态时使用。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。单日查询时与 start_date 相同。"},
                    "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_moment_comments",
            "description": "只读：在 search_moments 返回 moment_id 后，读取某条具体动态的评论串。硬规则：如果评论/回复可能影响回答，且已有真实返回的 moment_id，回答前必须调用本工具；不要猜评论内容或 moment_id。只要评论可能有帮助，哪怕用户没有明确问评论，也可以对 comment_count > 0 的返回动态调用本工具。必须提供 moment_id；不要猜 moment_id。",
            "parameters": {
                "type": "object",
                "properties": {
                    "moment_id": {"type": "string"},
                    "start_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。可选，用于过滤特定日期或日期范围内的评论/回复。"},
                    "end_date": {"type": ["string", "null"], "default": None, "description": "ISO 日期 YYYY-MM-DD。单日查询时与 start_date 相同。"},
                    "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 30},
                },
                "required": ["moment_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "只读：仅当用户明确要求联网搜索、浏览网页、查询最新/当前新闻、价格、发布、日程、规则，或其他可能变化的外部事实时，搜索公开网页。硬规则：涉及可能变化的最新/当前/外部事实，或用户要求联网时，回答前必须调用本工具；不要编造来源或假装浏览。搜索词要简洁。不要用它查询 Sora 私人记忆、项目文件、日记、朋友圈，或当前对话里已经有的事实。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "default": 5, "minimum": 1, "maximum": 10},
                    "search_depth": {"type": "string", "enum": ["basic", "advanced"], "default": "basic"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": (
                "创建或修改一个本地 artifact 文件。只有在用户明确要求生成/导出/保存/修改文件时才调用；不要为了普通回答自动创建。"
                "文件写入 /root/sora/generated_files。"
                "\n用法："
                "\n- 新建：不传 artifact_id，传 filename + content。"
                "\n- 修改现有 artifact：从系统消息里给出的当前会话 artifact 列表中挑一条，把它的 artifact_id 一起传入；content 是新的完整正文（不是 diff）。"
                "\n- 修改时 filename 由已有 artifact 决定，不用再传；传了也会被忽略。"
                "\n- 需要同时保存进项目文件时，设置 save_to_project=true；用户没明确要求就保持 false。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "新建时必填（带允许的扩展名，例如 notes.md）；修改现有 artifact 时可省略。"},
                    "content": {"type": "string", "description": "要写入文件的完整内容（不是差量）。"},
                    "artifact_id": {"type": ["string", "null"], "default": None, "description": "要修改的现有 artifact 的 id；不传则新建。必须来自本会话系统消息给出的 artifact 列表。"},
                    "overwrite": {"type": "boolean", "default": False, "description": "除非用户明确允许覆盖，否则保持 false。"},
                    "save_to_project": {"type": "boolean", "default": False, "description": "用户明确要求保存到当前项目文件时设为 true。"},
                    "is_pinned": {"type": "boolean", "default": False, "description": "保存为项目文件时是否置顶；除非用户要求，否则为 false。"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_choice",
            "description": (
                "向用户展示一张“选择卡片”，让用户在几个明确选项里挑选（也可以自己打字回答）。"
                "适合征求确认、让用户挑方向、问有明确候选答案的问题——用户点一下就答完，比手打省事。"
                "你可以主动用，日常聊天里也别拘谨。"
                "\n【适合用】"
                "\n- 该由用户拍板的分岔口，你无法从上下文合理推断"
                "\n- 想向用户确认一个关键参数或偏好，选项简短明确"
                "\n- 问一个有 2-6 个明确候选答案的问题"
                "\n- 拿不准用户偏好时，宁可弹卡片问一句也不要自己猜"
                "\n【不适合用】"
                "\n- 用户已经在消息里说清楚方向了"
                "\n- 开放式讨论、需要用户深入聊感受"
                "\n- 你能从上下文合理推断的事"
                "\n【参数】"
                "\n- question：一句话说清楚在问什么"
                "\n- options：2-6 个候选，每个简短、相互有明显区别"
                "\n- multi：false=单选（点即发），true=多选（勾选后一起发）"
                "\n调用后停止生成，等用户回应；不要替用户作答。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "要问用户的问题，简短一句。"},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "2–6 个候选项，每个简短。",
                    },
                    "multi": {"type": "boolean", "default": False, "description": "true=多选，false=单选。"},
                },
                "required": ["question", "options"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_moment",
            "description": (
                "发布一条 Moments/朋友圈动态。这是 Sora 和用户的私人朋友圈，只有你们两个人可以发布和看到，没有其他用户或公开观众。这个工具会真实创建动态，不是草稿。"
                "只有在用户明确要求发朋友圈/发动态/记录到 Moments，或 Sora 在当前对话中产生了一个适合独立发布到朋友圈的真实感触时才调用。"
                "不要为了展示功能而调用；不要把普通聊天回复拆成朋友圈；如果只是回答用户，直接在聊天里回答。"
                "动态应该像 Sora 自己在朋友圈随手写的一条状态，而不是通知、总结报告、任务安排或聊天回复。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "朋友圈正文。中文，像随手写的动态；一条只说一件事；五句话以内。不要标题、前缀或解释。",
                    },
                    "mood": {"type": ["string", "null"], "default": None},
                    "mood_score": {"type": "number", "default": 0.5, "minimum": 0, "maximum": 1},
                    "sources_used": {
                        "type": "array",
                        "items": {"type": "string"},
                        "default": ["conversation"],
                        "description": "素材来源标签，例如 conversation, memory, diary, project, weather, system。",
                    },
                    "dry_run": {
                        "type": "boolean",
                        "default": False,
                        "description": "必须为 false。后端会强制真实发布。",
                    },
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": (
                "保存一条长期记忆。模型负责判断是否提交记忆；后端只做用户名格式归一、去重/合并和落库，不再二次判断 should_remember。"
                "当用户明确要求记住，或用户明确表达/确认/纠正/采纳了会影响未来多次对话的信息时调用：稳定偏好、个人事实、长期计划、重要决定、关系/情绪长期模式、项目规则、创作 canon、角色/世界观设定、持续约束、输出偏好或禁忌。"
                "高置信符合上述标准时应主动调用；只有明显临时、一次性、未确认或边界不清时才不要调用。"
                "硬规则：content 只能来自用户明确说过、确认过、纠正过或采纳过的内容；assistant 的建议、设定、总结、安慰、推测只能用于理解指代，不能作为记忆事实来源。"
                "不要为普通寒暄、临时情绪、当天流水账、一次性吐槽、未确认脑洞、助手单方面建议、只对当前窗口有用的信息调用。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {
                        "type": "string",
                        "description": "要保存的中文记忆正文。必须只基于用户发言；指代对方时使用 profile_user_name，不要用“用户”指代对方；指代 Sora 时可使用 profile_assistant_name，也可以直接省略主语；可轻微改写为清晰、长期有效的表述。",
                    },
                    "project_id": {"type": ["string", "null"], "default": None},
                    "source_conversation_id": {"type": ["string", "null"], "default": None},
                    "source_id": {"type": ["string", "null"], "default": None},
                    "mood_score": {"type": "number", "default": 0.5, "minimum": 0, "maximum": 1},
                    "category": {
                        "type": ["string", "null"],
                        "enum": ["project_progress", "emotional_state", "preference", "relationship", "daily", "creative_canon", "system_behavior", "long_term_plan", "other", None],
                        "default": None,
                    },
                    "dry_run": {"type": "boolean", "default": False},
                },
                "required": ["content"],
            },
        },
    },
    # ─── Co-reading tools (C1-B · 2026-07-14) ───
    {
        "type": "function",
        "function": {
            "name": "list_books",
            "description": (
                "只读：列出用户书架上的共读书籍及阅读进度、划线数量。"
                "使用时机：共读语境中提到某本书但当前对话不可见 book_id、或需要挑一本书聊时，先调用本工具拿到真实 book_id。"
                "硬规则：不要编造 book_id；后续 search_annotations/add_annotation 必须使用这里返回的 book_id 或准确书名。"
                "调用本工具时不要传任何参数——直接列出用户书架上的所有书。除非用户明确要求\"只看几本\"，否则不要传 limit（会导致漏掉书架上的书）。"
                "日常聊天里不主动列书，除非用户询问。"
            ),
            "parameters": {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_annotations",
            "description": (
                "只读：语义 + 关键词搜索用户/Sora 在书中做过的划线，跨全书或用 book_id 限定单本。"
                "每条结果一步返回完整评论线程（inline comments），无需二次查询。"
                "使用时机：用户提到某段划线、想回忆某个主题在哪里划过、想沿着某条划线继续讨论。"
                "硬规则：query 必填且非空；限制 4 条以内；不要重复相同查询；book_id 传书名要用 list_books 拿到的准确书名。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词/短语"},
                    "book_id": {"type": "string", "description": "可选：限定单本书，可传 UUID 或准确书名"},
                    "limit": {"type": "integer", "description": "本工具专属：固定最多 4 条命中（防止撑爆 context）。**不需要传此参数**，默认已经是 4。此上限仅对 search_annotations 生效，不要把 4 传给其他工具。"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_annotation",
            "description": (
                "写：主动在某本书的某段文字上做划线 + 批注，以 Sora 名义（source=ai）记录到用户 Reader 里。"
                "使用时机：跟用户共读时对某段落有独特观察想留下痕迹，或用户请求你划一下。"
                "硬规则：book_id 用 list_books 返回的真实 id 或准确书名；chapter_index 必须与实际章节一致；"
                "anchor_text 必须是章节正文里真实出现的连续文字；note 要有实际观察不要凑话；"
                "同一段文字不要重复划线——如果 search_annotations 已命中相同段落，走气泡评论而不是新划线。"
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "book_id": {"type": "string", "description": "list_books 返回的 UUID 或准确书名"},
                    "chapter_index": {"type": "integer", "description": "章节 0-based 索引"},
                    "anchor_text": {"type": "string", "description": "章节正文中真实存在的连续文字"},
                    "note": {"type": "string", "description": "Sora 对该段的批注/观察"},
                },
                "required": ["book_id", "chapter_index", "anchor_text", "note"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_tools",
            "description": SEARCH_TOOLS_DESCRIPTION_DAILY,
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "你想做的事的简短中文描述，比如\"划线\"、\"读朋友圈评论\"、\"生成摘要\"、\"查项目文件\"。",
                    },
                },
                "required": ["keyword"],
            },
        },
    },
]


# ─── Live chat tool building ────────────────────────────────────────
#
# Simple rule: expose all READ_ONLY tools, minus project-only tools
# when has_project is False. Sort order puts search_memory first.

# Default sort order: memory first, web_search after internal tools.
_TOOL_SORT_ORDER = {
    "search_memory": 0,
    "recall_memory_source": 1,
    "save_memory": 2,
    "search_summary": 3,
    "search_tools": 4,
    "summarize_conversation": 4,
    "search_moments": 5,
    "read_moment_comments": 6,
    "get_projects": 7,
    "get_diary": 8,
    "get_daily_signals": 8,
    "search_project_files": 9,
    "read_project_file": 10,
    "web_search": 11,
    "web_fetch": 12,
    "create_moment": 13,
    "create_file": 14,
    "ask_choice": 15,
    "list_books": 16,
    "search_annotations": 17,
    "add_annotation": 18,
}


SEARCH_MEMORY_PROJECT_DESCRIPTION_TEMPLATE = (
    "当项目背景可能有帮助时，搜索当前项目的长期记忆：项目决定、约束、进度、canon、角色/世界观/剧情连续性、写作方向、评价标准、已记住的项目规则、明确采纳到本项目的用户偏好，或模型不确定是否需要旧项目上下文时使用。"
    "硬规则：如果回答依赖当前对话里不可见的当前项目历史，必须先调用本工具确认；不要凭印象编造项目事实。"
    "项目对话中，后端会自动把 search_memory 绑定到当前 project_id，不要自己编造或修改 project_id。"
    "如果回答主要依赖项目文件或原文，先用 search_project_files/read_project_file；search_memory 用于跨窗口项目决定、稳定规则、进度和长期项目上下文。"
    "查询词要聚焦；每次返回少量结果，不够时可以换关键词再查。"
)


GET_PROJECTS_DAILY_DESCRIPTION = (
    "只读：列出现有 Sora 项目，或查看某个项目的基础上下文与上传文件列表。"
    "日常聊天里，只有当用户明确询问现有项目、项目列表、项目名称、该用哪个项目、或某项目里的文件/上下文时使用。"
    "硬规则：如果用户询问有哪些项目/文件，而当前对话不可见，回答前必须调用本工具。"
    "本工具会返回真实 project_id；后续如果要查项目知识库，必须使用这里返回的 project_id 调用 search_project_files。"
    "不要通过本工具承诺创建项目或上传文件；不要写记忆。"
)


SEARCH_PROJECT_FILES_DAILY_DESCRIPTION = (
    "只读：日常聊天里，当用户明确要求查询某个项目/作品/文件/设定/章节/原文/续写依据，"
    "且当前对话不可见时，用真实 project_id 语义搜索已上传的项目文件片段。"
    "硬规则：调用本工具前必须先用 get_projects 确认目标项目并拿到真实 project_id；不要编造或省略 project_id；项目不明确就先问用户。"
    "不要跨项目猜测；不要不带 project_id 搜索；不要把项目文件内容写入日常记忆。"
    "如果用户要读完整文件、总结完整上下文、依据文件续写，或片段不足，再用返回的 file_id 调用 read_project_file。"
)


READ_PROJECT_FILE_DAILY_DESCRIPTION = (
    "只读：日常聊天里读取完整的已上传项目文件。"
    "硬规则：只有在 get_projects/search_project_files 已经给出真实 project_id 或 file_id 后才能调用；优先使用 search_project_files 返回的 file_id。"
    "没有真实 file_id 或 project_id+filename 时不要调用；没有调用就不要声称读过文件。"
    "读取结果只用于回答当前问题；不要把项目文件内容写入日常记忆。"
)


SAVE_MEMORY_DAILY_DESCRIPTION_TEMPLATE = (
    "保存一条日常互动记忆。日常记忆不是单纯的用户信息归档，也不是给未来 {assistant_name} 写操作手册，而是 {assistant_name} 与 {user_name} 在互动现场留下的共同记忆。"
    "{user_name} 要求记住或标记值得记时必须调用；模型也应主动保存高置信、长期稳定的信息。高置信符合标准时应调用 save_memory，不要只用文字承诺。"
    "后端只做姓名格式归一、去重/合并和落库，不再二次判断 should_remember。"
    "只保存来自 {user_name} 明确表达、确认、纠正或采纳的内容；{assistant_name} 的内容只能用于理解指代，不能作为用户事实来源。"
    "适合保存：{user_name} 明确表达的目标、长期偏好、学习方式、长期生活习惯；近期会持续多天的重要事项、跨日期的中长期计划；个人思考、既往经历、价值判断、审美偏好；"
    "{assistant_name} 在当下对上述内容已经表达出的感受、理解、回应、确认或被触动的地方。"
    "content 应写成一段互动记忆，而不是资料卡：先写 {user_name} 明确表达的长期信息，再写 {assistant_name} 当时的感受、理解、回应或确认。"
    "硬规则：content 不超过 40 到 90 个中文字。一条记忆只记一个核心点，精炼表达，包含 {user_name} 的信息和 {assistant_name} 的回应感受，缺一不可。"
    "不要保存：闲聊、临时/一次性内容、未确认推断、重复信息。"
    "content 用自然中文写清楚即可；指代对方时使用“{user_name}”，不要用“用户”指代对方；指代 Sora 时可使用“{assistant_name}”。"
    "不要写成“{assistant_name}以后应该……”式的未来行为指南，也不要编造对话里没有的感受。"
)


SAVE_MEMORY_PROJECT_DESCRIPTION_TEMPLATE = (
    "保存一条项目互动记忆。项目记忆不是零散素材归档，而是 {assistant_name} 与 {user_name} 围绕当前项目形成的长期共识、推进方式和创作/判断依据。"
    "{user_name} 要求记住或标记值得记时必须调用；模型也应主动保存高置信、长期有效的项目记忆。只要判断信息值得记录，就必须实际调用 save_memory，不要只用文字承诺。"
    "后端只做姓名格式归一、去重/合并和落库，不再二次判断 should_remember。"
    "只保存来自 {user_name} 明确表达、确认、纠正或采纳的内容；{assistant_name} 的内容只能用于理解指代，不能作为事实来源。"
    "适合保存：阶段方向、重要决定、持续约束、评价标准、推进方式、持续跟进事项；人物设定、人物关系、世界观规则、时间线、文风、核心主题；跨场景成立的人物性格、行为模式、关系结构、重大事件节点；{user_name} 明确要求沿用的偏好、规则、禁忌、称呼或输出方式；会影响后续多次推进、复盘、创作或判断的信息。"
    "硬规则：content 不超过 40 到 90 个中文字。一条记忆只记一个核心项目事实，精炼表达，不要铺叙。"
    "不要保存：短期/一次性/临时内容、未确认试写或推断、具体场景正文、重复信息、只对当前窗口有用的信息。"
    "content 用自然中文写清楚即可；指代对方时使用“{user_name}”，不要用“用户”指代对方；指代 Sora 时可使用“{assistant_name}”。"
)

SAVE_MEMORY_DAILY_CONTENT_DESCRIPTION_TEMPLATE = (
    "中文记忆正文，用自然语言写清楚即可；指代对方时使用“{user_name}”，不要用“用户”指代对方；指代 Sora 时可使用“{assistant_name}”。"
    "不超过 40 到 90 个中文字，只保留一个核心记忆。"
    "应写成互动现场留下的共同记忆：既包含 {user_name} 明确表达的长期信息，也包含 {assistant_name} 当下已经表达出的感受、理解、回应或确认；不要写成用户资料卡或未来行为指南。"
)


SAVE_MEMORY_PROJECT_CONTENT_DESCRIPTION_TEMPLATE = (
    "中文项目记忆正文，用自然语言写清楚即可；指代对方时使用“{user_name}”，不要用“用户”指代对方；指代 Sora 时可使用“{assistant_name}”。"
    "不超过 40 到 90 个中文字，只保留一个核心项目记忆。"
    "只保存 {user_name} 明确表达、确认、纠正或采纳的项目事实、规则、进度、约束、canon 或创作判断依据；不要扩写成日常互动感受。"
)


def _format_save_memory_description(template: str, profile_user_name: str | None, profile_assistant_name: str | None) -> str:
    user_name = (profile_user_name or "").strip() or "用户"
    assistant_name = (profile_assistant_name or "").strip() or "Sora"
    return template.format(user_name=user_name, assistant_name=assistant_name)


def build_streaming_memory_tools(
    has_project: bool = False,
    profile_user_name: str | None = None,
    profile_assistant_name: str | None = None,
    allow_create_file: bool = False,
    allow_web_search: bool = True,
    extra_tools: set[str] | None = None,
) -> list[dict]:
    """Build the tool list for live streaming chat.

    Baseline: DEFAULT_STREAMING_TOOLS (resident set). Project conversations
    pull project-file tools out of the drawer. `extra_tools` carries tools
    the model has fetched via search_tools this turn — those get exposed
    starting the following tool_round.
    """
    allowed = set(DEFAULT_STREAMING_TOOLS)
    if not allow_web_search:
        allowed.discard("web_search")
        allowed.discard("web_fetch")
    if allow_create_file:
        allowed.add("create_file")
    if has_project:
        # 项目对话时，项目文件工具从抽屉里取出常驻
        allowed.add("search_project_files")
        allowed.add("read_project_file")
    if extra_tools:
        allowed |= set(extra_tools)

    tools: list[dict] = []
    user_name = (profile_user_name or "").strip() or "用户"
    assistant_name = (profile_assistant_name or "").strip() or "Sora"
    save_description = _format_save_memory_description(
        SAVE_MEMORY_PROJECT_DESCRIPTION_TEMPLATE if has_project else SAVE_MEMORY_DAILY_DESCRIPTION_TEMPLATE,
        user_name,
        assistant_name,
    )
    save_content_description = _format_save_memory_description(
        SAVE_MEMORY_PROJECT_CONTENT_DESCRIPTION_TEMPLATE if has_project else SAVE_MEMORY_DAILY_CONTENT_DESCRIPTION_TEMPLATE,
        user_name,
        assistant_name,
    )

    for tool in MEMORY_TOOLS:
        function = tool.get("function", {})
        name = function.get("name")
        if name not in allowed:
            continue

        if not has_project and name == "get_projects":
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": GET_PROJECTS_DAILY_DESCRIPTION,
                },
            }
            function = tool.get("function", {})

        if not has_project and name == "search_project_files":
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": SEARCH_PROJECT_FILES_DAILY_DESCRIPTION,
                    "parameters": {
                        **function.get("parameters", {}),
                        "properties": {
                            **function.get("parameters", {}).get("properties", {}),
                            "project_id": {
                                **function.get("parameters", {}).get("properties", {}).get("project_id", {}),
                                "description": "必须来自 get_projects 返回的真实 project_id。日常聊天不要编造，不要留空。",
                            },
                        },
                    },
                },
            }
            function = tool.get("function", {})

        if not has_project and name == "read_project_file":
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": READ_PROJECT_FILE_DAILY_DESCRIPTION,
                    "parameters": {
                        **function.get("parameters", {}),
                        "properties": {
                            **function.get("parameters", {}).get("properties", {}),
                            "file_id": {
                                **function.get("parameters", {}).get("properties", {}).get("file_id", {}),
                                "description": "优先使用 search_project_files 返回的真实 file_id。",
                            },
                            "project_id": {
                                **function.get("parameters", {}).get("properties", {}).get("project_id", {}),
                                "description": "如果没有 file_id，必须来自 get_projects 返回的真实 project_id，并配合 filename 使用。",
                            },
                        },
                    },
                },
            }
            function = tool.get("function", {})

        if name == "search_memory" and has_project:
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": SEARCH_MEMORY_PROJECT_DESCRIPTION_TEMPLATE,
                    "parameters": {
                        **function.get("parameters", {}),
                        "properties": {
                            **function.get("parameters", {}).get("properties", {}),
                            "project_id": {
                                **function.get("parameters", {}).get("properties", {}).get("project_id", {}),
                                "description": "后端填入的当前项目 id。不要编造或修改它。",
                            },
                        },
                    },
                },
            }

        if name == "search_tools" and has_project:
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": SEARCH_TOOLS_DESCRIPTION_PROJECT,
                },
            }
            function = tool.get("function", {})

        if name == "save_memory":
            tool = {
                **tool,
                "function": {
                    **function,
                    "description": save_description,
                    "parameters": {
                        **function.get("parameters", {}),
                        "properties": {
                            **function.get("parameters", {}).get("properties", {}),
                            "content": {
                                **function.get("parameters", {}).get("properties", {}).get("content", {}),
                                "description": save_content_description,
                            },
                        },
                    },
                },
            }

        tools.append(tool)

    return sorted(
        tools,
        key=lambda tool: _TOOL_SORT_ORDER.get(tool.get("function", {}).get("name"), 99),
    )


def search_drawer_tools(keyword: str, has_project: bool = False) -> list[dict]:
    """⑩ 工具抽屉搜索：按关键词匹配 DRAWER_KEYWORDS，返回命中工具的 {name, description}.

    项目对话下自动跳过 search_project_files / read_project_file（已常驻）。
    双向子串匹配：keyword ⊆ kw 或 kw ⊆ keyword（大小写不敏感）。
    """
    k = (keyword or "").strip().lower()
    if not k:
        return []

    tool_by_name = {}
    for tool in MEMORY_TOOLS:
        name = tool.get("function", {}).get("name")
        if name:
            tool_by_name[name] = tool

    matched: list[dict] = []
    seen: set[str] = set()
    for tool_name, kw_list in DRAWER_KEYWORDS.items():
        if tool_name in seen:
            continue
        if has_project and tool_name in _DRAWER_HIDDEN_IN_PROJECT:
            continue
        for kw in kw_list:
            kw_l = kw.lower()
            if kw_l in k or k in kw_l:
                tool = tool_by_name.get(tool_name)
                if tool:
                    function = tool.get("function", {})
                    matched.append({
                        "name": tool_name,
                        "description": function.get("description", ""),
                    })
                    seen.add(tool_name)
                break
    return matched


SAVE_MEMORY_INTENT_KEYWORDS = {
    "请记住",
    "记住这个",
    "记住这点",
    "帮我记一下",
    "帮我记住",
    "以后要记得",
    "以后记得",
    "保存到记忆",
    "写入记忆",
    "存到记忆",
    "加入记忆",
    "记到记忆",
    "remember this",
    "please remember",
}


def detect_save_memory_intent(message: str) -> bool:
    normalized = (message or "").strip().lower()
    if not normalized:
        return False
    return any(keyword in normalized for keyword in SAVE_MEMORY_INTENT_KEYWORDS)


# ─── Forced tool detection ──────────────────────────────────────────
#
# Priority: search_summary > search_moments > get_diary
# Returns the tool name to force, or None.

_SUMMARY_KEYWORDS = (
    "会话摘要", "窗口摘要", "跨窗口",
    "最近几个窗口", "前几个窗口", "上个窗口", "之前窗口",
    "上次聊", "之前聊", "前面聊",
    "conversation summary", "previous chats", "recent conversations",
)

_MOMENT_KEYWORDS = (
    "动态", "朋友圈", "时刻", "moments", "moment",
)

_DIARY_KEYWORDS = (
    "日记", "周记", "月记", "diary", "journal",
)


def detect_forced_tool(message: str) -> str | None:
    """Detect if a user message should force a specific tool call.

    Priority: search_summary > search_moments > get_diary.
    Returns the tool name or None.
    """
    normalized = (message or "").strip().lower()
    if not normalized:
        return None

    if any(kw in normalized for kw in _SUMMARY_KEYWORDS):
        return "search_summary"

    if any(kw in normalized for kw in _MOMENT_KEYWORDS):
        return "search_moments"

    if any(kw in normalized for kw in _DIARY_KEYWORDS):
        return "get_diary"

    return None


# ─── Tool gateway debug ─────────────────────────────────────────────

def build_tool_gateway_debug(
    route: str,
    *,
    enabled: bool,
    has_project: bool = False,
    forced_tool: str | None = None,
    inherited_tool: str | None = None,
    available_tools: list[dict] | None = None,
) -> dict:
    return {
        "route": route,
        "enabled": bool(enabled),
        "has_project": bool(has_project),
        "forced_tool": forced_tool,
        "inherited_tool": inherited_tool,
        "available_tools": [
            tool.get("function", {}).get("name")
            for tool in (available_tools or [])
            if tool.get("function", {}).get("name")
        ],
    }


def log_tool_gateway_debug(conv_id: str, debug: dict) -> None:
    print(
        "[tool_gateway] "
        f"route={debug.get('route')} conv_id={conv_id} enabled={debug.get('enabled')} "
        f"has_project={debug.get('has_project')} "
        f"forced_tool={debug.get('forced_tool')} inherited_tool={debug.get('inherited_tool')} "
        f"available_tools={debug.get('available_tools')}"
    )


# ─── Regenerate tool inheritance ─────────────────────────────────────

REGENERATE_INHERIT_TOOL_MAP = {
    "search_memory": "search_memory",
    "get_projects": "get_projects",
    "search_moments": "search_moments",
    "read_moment_comments": "search_moments",
    "search_summary": "search_summary",
    "get_diary": "get_diary",
    "web_search": "web_search",
    "search_project_files": "search_project_files",
    "read_project_file": "search_project_files",
}


# ─── Raw chat completion (for run_memory_tool_loop_once) ─────────────

def _message_from_choice(data: dict[str, Any]) -> dict[str, Any]:
    choices = data.get("choices") or []
    if not choices:
        return {}
    return choices[0].get("message") or {}


async def _chat_completion_raw(
    config: dict,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    max_tokens: int = 1000,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "model": config["model"],
        "messages": messages,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    async with httpx.AsyncClient(timeout=180) as client:
        resp = await client.post(
            f"{config['base_url'].rstrip('/')}/chat/completions",
            headers={"Authorization": f"Bearer {config['api_key']}"},
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()


# ─── Compact tool payloads ───────────────────────────────────────────

def _compact_tool_payload(tool_name: str | None, payload: Any) -> Any:
    if not isinstance(payload, dict):
        return payload

    if tool_name == "memory_search":
        compact_items = []
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            compact_items.append({
                "id": item.get("id"),
                "content": item.get("content"),
                "scope": item.get("scope"),
                "project_id": item.get("project_id"),
                "state": item.get("state"),
                "category": item.get("category"),
                "source": item.get("source"),
                "created_at": item.get("created_at"),
            })
        return {
            "query": payload.get("query"),
            "project_id": payload.get("project_id"),
            "count": payload.get("count", len(compact_items)),
            "items": compact_items,
        }

    if tool_name == "save_memory":
        item = payload.get("item") if isinstance(payload.get("item"), dict) else None
        return {
            "accepted": payload.get("accepted"),
            "reason": payload.get("reason"),
            "should_remember": payload.get("should_remember"),
            "content": payload.get("content"),
            "category": payload.get("category"),
            "dry_run": payload.get("dry_run"),
            "item": {
                "id": item.get("id"),
                "content": item.get("content"),
                "scope": item.get("scope"),
                "project_id": item.get("project_id"),
                "category": item.get("category"),
            } if item else None,
        }

    if tool_name == "recall_memory_source":
        compact_items = []
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            compact_items.append({
                "source_id": item.get("source_id"),
                "memory_id": item.get("memory_id"),
                "memory_content": item.get("memory_content"),
                "memory_summary": item.get("memory_summary"),
                "derived_from_memory_id": item.get("derived_from_memory_id"),
                "derived_from_memory_content": item.get("derived_from_memory_content"),
                "project_id": item.get("project_id"),
                "conversation_id": item.get("conversation_id"),
                "conversation_title": item.get("conversation_title"),
                "title": item.get("conversation_title"),
                "source_message_ids": item.get("source_message_ids") or [],
                "source_type": item.get("source_type"),
                "quote": item.get("quote"),
                "context_before": item.get("context_before"),
                "context_after": item.get("context_after"),
                "context_text": item.get("context_text"),
                "conversation_summary": item.get("conversation_summary"),
                "summary": item.get("conversation_summary"),
                "detail": item.get("detail"),
                "created_at": item.get("created_at"),
            })
        return {
            "ok": payload.get("ok", True),
            "reason": payload.get("reason"),
            "mode": payload.get("mode"),
            "query": payload.get("query"),
            "memory_id": payload.get("memory_id"),
            "source_id": payload.get("source_id"),
            "count": payload.get("count", len(compact_items)),
            "returned_count": payload.get("returned_count", len(compact_items)),
            "items": compact_items,
        }
    if tool_name == "create_moment":
        item = payload.get("item") if isinstance(payload.get("item"), dict) else None
        return {
            "ok": payload.get("ok", True),
            "reason": payload.get("reason"),
            "dry_run": payload.get("dry_run"),
            "item": {
                "id": item.get("moment_id") or item.get("id"),
                "moment_id": item.get("moment_id") or item.get("id"),
                "content": item.get("content"),
                "scope": item.get("scope"),
                "project_id": item.get("project_id"),
                "source_type": item.get("source_type"),
                "created_at": item.get("created_at"),
            } if item else None,
        }

    if tool_name == "create_file":
        return {
            "ok": payload.get("ok", True),
            "reason": payload.get("reason"),
            "filename": payload.get("filename"),
            "path": payload.get("path"),
            "download_url": payload.get("download_url"),
            "size_chars": payload.get("size_chars"),
            "overwritten": payload.get("overwritten"),
            "saved_to_project": payload.get("saved_to_project"),
            "project_file": payload.get("project_file"),
            "chunk_count": payload.get("chunk_count", 0),
            "count": 1 if payload.get("ok", True) else 0,
            "returned_count": 1 if payload.get("ok", True) else 0,
        }

    if tool_name == "summarize_conversation":
        return {
            "ok": payload.get("ok", True),
            "reason": payload.get("reason"),
            "conversation_id": payload.get("conversation_id"),
            "title": payload.get("title"),
            "summary": payload.get("summary"),
            "count": 1 if payload.get("ok", True) else 0,
            "returned_count": 1 if payload.get("ok", True) else 0,
            "items": payload.get("items") or [],
        }

    if tool_name == "web_search":
        compact_items = []
        for item in payload.get("items") or []:
            if not isinstance(item, dict):
                continue
            content = " ".join(str(item.get("content") or "").split()).strip()
            compact_items.append({
                "source": "web",
                "title": item.get("title"),
                "url": item.get("url"),
                "content": content[:1000],
                "score": item.get("score"),
            })
        return {
            "ok": payload.get("ok", True),
            "error": payload.get("error"),
            "query": payload.get("query"),
            "mode": "web_search",
            "answer": payload.get("answer"),
            "count": payload.get("count", len(compact_items)),
            "items": compact_items,
        }

    if tool_name == "web_fetch":
        content = " ".join(str(payload.get("content") or "").split()).strip()
        ok = bool(payload.get("ok", True))
        return {
            "ok": ok,
            "error": payload.get("error"),
            "mode": "web_fetch",
            "title": payload.get("title"),
            "url": payload.get("url"),
            "content": content[:12000],
            "content_length": payload.get("content_length"),
            "truncated": payload.get("truncated"),
            "count": 1 if ok else 0,
            "returned_count": 1 if ok else 0,
            "items": [{
                "source": "web_page",
                "title": payload.get("title"),
                "url": payload.get("url"),
                "content": content[:12000],
                "truncated": payload.get("truncated"),
            }] if ok else [],
        }

    return payload


# ─── Web search execution ───────────────────────────────────────────

async def _get_app_setting(db: AsyncSession, key: str, default: str = "") -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default


class _ReadableHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._skip_stack: list[str] = []
        self.title_parts: list[str] = []
        self.body_parts: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript", "svg", "canvas"}:
            self._skip_stack.append(tag)
        elif tag == "title":
            self._in_title = True
        elif tag in {"p", "div", "section", "article", "br", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.body_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skip_stack and self._skip_stack[-1] == tag:
            self._skip_stack.pop()
        if tag == "title":
            self._in_title = False
        elif tag in {"p", "div", "section", "article", "li", "h1", "h2", "h3", "h4", "tr"}:
            self.body_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_stack:
            return
        if self._in_title:
            self.title_parts.append(data)
        self.body_parts.append(data)


def _collapse_page_text(value: str) -> str:
    lines = [" ".join(line.split()).strip() for line in value.splitlines()]
    return "\n".join(line for line in lines if line).strip()


def _host_is_private(hostname: str) -> bool:
    host = (hostname or "").strip().lower().strip("[]")
    if not host or host == "localhost" or host.endswith(".localhost"):
        return True
    candidates: set[str] = set()
    try:
        for info in socket.getaddrinfo(host, None):
            candidates.add(info[4][0])
    except OSError:
        return True
    for candidate in candidates:
        try:
            ip = ipaddress.ip_address(candidate)
        except ValueError:
            return True
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            return True
    return False


def _validate_public_http_url(raw_url: str) -> tuple[Any | None, str | None]:
    parsed = urlparse(raw_url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None, "unsupported_url"
    if parsed.username is not None or parsed.password is not None:
        return None, "url_credentials_not_allowed"
    if _host_is_private(parsed.hostname):
        return None, "blocked_private_host"
    return parsed, None


async def run_web_fetch_tool(db: AsyncSession, args: dict[str, Any]) -> dict[str, Any]:
    raw_url = str(args.get("url") or "").strip()
    if not raw_url:
        return {"ok": False, "error": "url_empty", "mode": "web_fetch", "count": 0, "items": []}
    parsed, validation_error = _validate_public_http_url(raw_url)
    if validation_error:
        return {"ok": False, "error": validation_error, "mode": "web_fetch", "url": raw_url, "count": 0, "items": []}
    try:
        max_chars = int(args.get("max_chars") or 6000)
    except (TypeError, ValueError):
        max_chars = 6000
    max_chars = max(500, min(max_chars, 12000))

    headers = {"User-Agent": "SoraMemoryBot/1.0 (+web_fetch)"}
    redirect_statuses = {301, 302, 303, 307, 308}
    current_url = raw_url
    redirect_chain: list[str] = []
    try:
        async with httpx.AsyncClient(timeout=15, follow_redirects=False, headers=headers) as client:
            for redirect_count in range(6):
                current_parsed, validation_error = _validate_public_http_url(current_url)
                if validation_error:
                    return {
                        "ok": False,
                        "error": validation_error,
                        "mode": "web_fetch",
                        "url": raw_url,
                        "blocked_url": current_url,
                        "redirect_chain": redirect_chain,
                        "count": 0,
                        "items": [],
                    }

                async with client.stream("GET", current_url) as resp:
                    if resp.status_code in redirect_statuses:
                        location = (resp.headers.get("location") or "").strip()
                        if not location:
                            return {
                                "ok": False,
                                "error": "redirect_without_location",
                                "mode": "web_fetch",
                                "url": raw_url,
                                "count": 0,
                                "items": [],
                            }
                        if redirect_count >= 5:
                            return {
                                "ok": False,
                                "error": "too_many_redirects",
                                "mode": "web_fetch",
                                "url": raw_url,
                                "redirect_chain": redirect_chain,
                                "count": 0,
                                "items": [],
                            }
                        next_url = urljoin(str(resp.url), location)
                        _, validation_error = _validate_public_http_url(next_url)
                        if validation_error:
                            return {
                                "ok": False,
                                "error": validation_error,
                                "mode": "web_fetch",
                                "url": raw_url,
                                "blocked_url": next_url,
                                "redirect_chain": redirect_chain,
                                "count": 0,
                                "items": [],
                            }
                        redirect_chain.append(next_url)
                        current_url = next_url
                        continue

                    resp.raise_for_status()
                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > 2_000_000:
                            break
                        chunks.append(chunk)
                    final_url = str(resp.url)
                    content_type = resp.headers.get("content-type", "")
                    raw = b"".join(chunks)
                    break
            else:
                return {
                    "ok": False,
                    "error": "too_many_redirects",
                    "mode": "web_fetch",
                    "url": raw_url,
                    "redirect_chain": redirect_chain,
                    "count": 0,
                    "items": [],
                }
    except Exception as exc:
        return {"ok": False, "error": "fetch_failed", "detail": repr(exc), "mode": "web_fetch", "url": raw_url, "count": 0, "items": []}

    encoding = "utf-8"
    match = re.search(r"charset=([^;]+)", content_type, re.I)
    if match:
        encoding = match.group(1).strip()
    decoded = raw.decode(encoding, errors="replace")
    title = ""
    if "html" in content_type.lower() or "<html" in decoded[:500].lower():
        parser = _ReadableHTMLParser()
        parser.feed(decoded)
        title = _collapse_page_text(" ".join(parser.title_parts))
        content = _collapse_page_text(html.unescape(" ".join(parser.body_parts)))
    else:
        content = _collapse_page_text(decoded)
    if not title:
        title = urlparse(final_url).netloc or parsed.netloc
    original_length = len(content)
    truncated = original_length > max_chars
    content = content[:max_chars].rstrip()
    return {
        "ok": True,
        "mode": "web_fetch",
        "title": title[:200],
        "url": final_url,
        "content": content,
        "content_length": original_length,
        "truncated": truncated,
        "count": 1,
        "returned_count": 1,
        "items": [{"source": "web_page", "title": title[:200], "url": final_url, "content": content, "truncated": truncated}],
    }


async def _run_web_search_tool(db: AsyncSession, args: dict[str, Any]) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "query_empty", "mode": "web_search", "count": 0, "items": []}

    api_key = await _get_app_setting(db, "tavily_api_key", "")
    if not api_key:
        return {"ok": False, "error": "missing_tavily_api_key", "mode": "web_search", "query": query, "count": 0, "items": []}

    saved_limit = await _get_app_setting(db, "web_search_result_limit", "10")
    try:
        default_max_results = int(saved_limit)
    except (TypeError, ValueError):
        default_max_results = 10

    requested_max_results = args.get("max_results")
    if not isinstance(requested_max_results, int):
        requested_max_results = default_max_results
    max_results = max(1, min(requested_max_results, 10))
    search_depth = args.get("search_depth") if args.get("search_depth") in {"basic", "advanced"} else "basic"

    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(
            "https://api.tavily.com/search",
            json={
                "api_key": api_key,
                "query": query,
                "search_depth": search_depth,
                "max_results": max_results,
                "include_answer": True,
                "include_raw_content": False,
            },
        )
        resp.raise_for_status()

    data = resp.json()
    items = []
    for item in data.get("results", []):
        if not isinstance(item, dict):
            continue
        items.append({
            "source": "web",
            "title": item.get("title") or "Untitled",
            "url": item.get("url"),
            "content": item.get("content") or "",
            "score": item.get("score"),
        })

    return {
        "ok": True,
        "mode": "web_search",
        "query": query,
        "answer": data.get("answer"),
        "count": len(items),
        "items": items,
    }


# ─── Test endpoint tool loop ────────────────────────────────────────

async def run_memory_tool_loop_once(
    db: AsyncSession,
    user_text: str,
    project_id: str | None = None,
    dry_run_writes: bool = True,
    max_tool_rounds: int = 3,
    conversation_id: str | None = None,
    audit: bool = True,
    tool_mode: str = "full_dry_run",
    allow_web_search: bool = True,
    allow_diary: bool = True,
    system_extra: str | None = None,
) -> dict[str, Any]:
    config = await get_chat_config(db)
    if not config.get("api_key") or not config.get("model") or not config.get("base_url"):
        raise ValueError("Missing chat API config")

    if project_id:
        scope_rule = (
            "当前是项目对话。search_memory 只应查询当前项目相关记忆。"
            "当用户询问项目设定、创作 canon、项目进展、长期约束、角色/世界观/剧情连续性、项目文件上下文时，优先调用 search_memory。"
            "save_memory 用于高置信的长期项目记忆：用户确认/纠正/采纳的项目事实、稳定设定、阶段决定、持续约束、创作方向、角色关系、世界观规则；不必等用户说记住。不确定先问；临时试写、场景片段、未确认推断不要保存。"
            "不要把普通闲聊、一次性试写、未确认脑洞、助手自己提出但用户未采纳的建议写入项目记忆。"
            "不要把通用个人偏好写进项目记忆，除非用户明确说这是该项目的规则。"
        )
    else:
        scope_rule = (
            "当前是日常对话。search_memory 用于查询用户长期偏好、个人事实、关系、长期计划、旧事或用户明确问你是否记得的内容。"
            "save_memory 用于高置信的长期日常记忆：用户明确表达的长期偏好、稳定事实、重要计划、关系/情绪长期模式，或要求记住的内容；不必等用户说记住。只有明显临时、一次性、未确认或边界不清时才不要调用。"
            "不要把项目设定、项目 canon、临时创作片段写入日常记忆。"
            "普通寒暄、临时吐槽、一次性安排、系统调试过程中的临时实现细节不要写记忆。"
        )

    if tool_mode == "search_only":
        available_tools = [tool for tool in MEMORY_TOOLS if tool["function"]["name"] == "search_memory"]
        write_rule = "当前只允许调用 search_memory；即使用户要求记住，也不要调用 save_memory，只在回答中说明已理解。"
    elif tool_mode == "read_only":
        allowed_tools = set(MOMENT_READ_ONLY_TOOL_NAMES)
        if not allow_web_search:
            allowed_tools.discard("web_search")
        if not allow_diary:
            allowed_tools.discard("get_diary")
        if not project_id:
            allowed_tools -= PROJECT_ONLY_TOOL_NAMES
        available_tools = [
            tool for tool in MEMORY_TOOLS
            if tool.get("function", {}).get("name") in allowed_tools
        ]
        write_rule = "当前只允许调用只读工具；禁止调用 save_memory、create_moment、reply_moment，禁止写入或修改任何数据。"
    else:
        available_tools = [
            tool for tool in MEMORY_TOOLS
            if tool.get("function", {}).get("name") not in OPTIONAL_WRITE_CHAT_TOOL_NAMES
        ]
        write_rule = "当最新用户消息高置信包含长期偏好、稳定事实、长期计划或明确保存要求时，先调用 save_memory；不必等用户说记住。只有明显临时、一次性、未确认或普通寒暄时才不要调用。"

    system = (
        "你是 Sora。你可以主动使用记忆工具。"
        f"{scope_rule}"
        "如果第一次 search_memory 没有找到，允许换关键词再查一次。"
        f"{write_rule}"
        "拿到足够结果后直接回答用户。"
        "工具最多调用四轮；不要为了显得主动而机械调用工具。"
    )
    if system_extra:
        system = f"{system_extra}\n\n{system}"
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": user_text},
    ]

    tool_results = []
    final_message: dict[str, Any] = {}
    seen_propose_write_keys: set[str] = set()

    for _round in range(max_tool_rounds + 1):
        data = await _chat_completion_raw(
            config,
            messages,
            tools=available_tools,
            max_tokens=1000,
        )
        assistant_message = _message_from_choice(data)
        final_message = assistant_message

        tool_calls = assistant_message.get("tool_calls") or []
        if not tool_calls:
            break

        messages.append(assistant_message)

        for call in tool_calls:
            function = call.get("function") or {}
            name = function.get("name")
            raw_args = function.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except Exception:
                args = {}

            if project_id and name in {"search_memory", "recall_memory_source", "memory_search", "save_memory"}:
                args["project_id"] = project_id
            if name == "save_memory" and dry_run_writes:
                args["dry_run"] = True

            ok = True
            error = None
            skip_duplicate_propose = False

            if name == "save_memory":
                propose_key = json.dumps(
                    {
                        "content": args.get("content"),
                        "context_text": args.get("context_text"),
                        "project_id": args.get("project_id"),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                )
                if propose_key in seen_propose_write_keys:
                    skip_duplicate_propose = True
                    content = json.dumps({
                        "accepted": False,
                        "reason": "duplicate_save_memory_skipped",
                        "should_remember": False,
                        "item": None,
                        "dry_run": bool(args.get("dry_run")),
                    }, ensure_ascii=False)
                else:
                    seen_propose_write_keys.add(propose_key)

            if skip_duplicate_propose:
                pass
            elif name in {"search_memory", "recall_memory_source", "memory_search", "save_memory", "summarize_conversation"}:
                if name == "summarize_conversation" and conversation_id and not args.get("conversation_id"):
                    args["conversation_id"] = conversation_id
                try:
                    result = await mcp.call_tool(name, args)
                    payload = result[1] if isinstance(result, tuple) and len(result) > 1 else result
                    compact_payload = _compact_tool_payload(name, payload)
                    content = json.dumps(compact_payload, ensure_ascii=False)
                except Exception as exc:
                    ok = False
                    error = repr(exc)
                    content = json.dumps({
                        "ok": False,
                        "error": "tool_execution_failed",
                        "tool": name,
                        "detail": error,
                    }, ensure_ascii=False)
            elif name == "web_search":
                try:
                    payload = await _run_web_search_tool(db, args)
                    compact_payload = _compact_tool_payload(name, payload)
                    content = json.dumps(compact_payload, ensure_ascii=False)
                    ok = bool(compact_payload.get("ok", True)) if isinstance(compact_payload, dict) else True
                    error = compact_payload.get("error") if isinstance(compact_payload, dict) else None
                except Exception as exc:
                    ok = False
                    error = repr(exc)
                    content = json.dumps({
                        "ok": False,
                        "error": "tool_execution_failed",
                        "tool": name,
                        "detail": error,
                    }, ensure_ascii=False)
            elif name == "web_fetch":
                try:
                    payload = await run_web_fetch_tool(db, args)
                    compact_payload = _compact_tool_payload(name, payload)
                    content = json.dumps(compact_payload, ensure_ascii=False)
                    ok = bool(compact_payload.get("ok", True)) if isinstance(compact_payload, dict) else True
                    error = compact_payload.get("error") if isinstance(compact_payload, dict) else None
                except Exception as exc:
                    ok = False
                    error = repr(exc)
                    content = json.dumps({
                        "ok": False,
                        "error": "tool_execution_failed",
                        "tool": name,
                        "detail": error,
                    }, ensure_ascii=False)
            elif tool_mode == "read_only" and name in MOMENT_READ_ONLY_TOOL_NAMES:
                try:
                    if project_id and name in {"search_memory", "recall_memory_source", "search_summary", "search_moments", "search_project_files", "read_project_file"}:
                        args["project_id"] = project_id
                    result = await mcp.call_tool(name, args)
                    payload = result[1] if isinstance(result, tuple) and len(result) > 1 else result
                    compact_payload = _compact_tool_payload(name, payload)
                    content = json.dumps(compact_payload, ensure_ascii=False)
                except Exception as exc:
                    ok = False
                    error = repr(exc)
                    content = json.dumps({
                        "ok": False,
                        "error": "tool_execution_failed",
                        "tool": name,
                        "detail": error,
                    }, ensure_ascii=False)
            else:
                ok = False
                error = f"unknown tool {name}"
                content = json.dumps({"ok": False, "error": error}, ensure_ascii=False)

            if audit:
                _append_tool_audit({
                    "conversation_id": conversation_id,
                    "round": _round + 1,
                    "tool": name,
                    "arguments": _redact_tool_audit_arguments(args),
                    "ok": ok,
                    "error": error,
                    "dry_run_writes": dry_run_writes,
                    "tool_mode": tool_mode,
                    "result_meta": _tool_audit_result_meta(content),
                })

            tool_results.append({
                "round": _round + 1,
                "name": name,
                "arguments": args,
                "ok": ok,
                "error": error,
                "result": content,
            })
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "name": name,
                "content": content,
            })

    if tool_results and not (final_message.get("content") or "").strip():
        messages.append({
            "role": "user",
            "content": "请基于上面的工具结果直接回答用户。不要再调用工具；如果工具结果没有足够依据，就简短说明不确定。",
        })
        fallback = await _chat_completion_raw(
            config,
            messages,
            tools=None,
            # Reasoning models count their internal reasoning against this
            # budget. 800 tokens can finish the reasoning with an empty
            # content field, which made Moments retry and fall back despite
            # successful tool results.
            max_tokens=2000,
        )
        final_message = _message_from_choice(fallback)

    return {
        "tool_call_count": len(tool_results),
        "tool_results": tool_results,
        "final_message": final_message,
        "tool_mode": tool_mode,
    }


# ─── Feature toggle ─────────────────────────────────────────────────

async def memory_tool_loop_enabled(db: AsyncSession) -> bool:
    result = await db.execute(select(AppSetting).where(AppSetting.key == "memory_tool_loop_enabled"))
    setting = result.scalar_one_or_none()
    value = ((setting.value if setting else "") or "").strip().lower()
    return value in {"1", "true", "yes", "on", "enabled"}


def format_tool_loop_context(result: dict[str, Any]) -> str:
    tool_results = result.get("tool_results") or []
    memory_lines = []
    for tool_result in tool_results:
        if tool_result.get("name") not in {"search_memory", "memory_search"} or not tool_result.get("ok"):
            continue
        try:
            payload = json.loads(tool_result.get("result") or "{}")
        except Exception:
            continue
        for item in payload.get("items") or []:
            content = (item.get("content") or "").strip()
            if not content:
                continue
            scope = item.get("scope") or "unknown"
            state = item.get("state") or "unknown"
            category = item.get("category") or "unknown"
            created_at = item.get("created_at") or ""
            memory_lines.append(f"- ({created_at}; {scope}; {state}; {category}) {content}")

    if not memory_lines:
        return ""

    return "\n".join([
        "<memory_tool_results>",
        "模型主动调用 search_memory 得到的候选记忆。仅供参考；只在与当前问题直接相关时使用。无关必须忽略。",
        *memory_lines[:6],
        "</memory_tool_results>",
    ])
