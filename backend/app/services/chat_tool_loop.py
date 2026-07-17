"""聊天流工具循环 executor（方案乙 Step 4b：从 chat_stream producer 抽出来）。

主 chat_stream 和 resume-choice 端点共享同一个 executor：
- 主 chat_stream 用初始 messages 起跑（tool_round_start=0，assistant_content_seed=""）
- resume-choice 端点用快照 + 追加了本轮 assistant_tool_message + tool_result 的
  tool_loop_messages 起跑（tool_round_start=snapshot.tool_round，assistant_content_seed=
  message.content + choice_record_md）

executor.run_streaming(queue) 里如果命中 ask_choice 会 raise PendingChoiceInterrupt，
调用方各自 catch 后决定 INSERT 或 UPDATE messages 表。
"""

import asyncio
import copy
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

from app.database import AsyncSessionLocal
from app.mcp_servers.memory_server import mcp as memory_mcp
from app.services.memory_tool_loop import (
    build_streaming_memory_tools,
    COREADING_TOOL_NAMES,
    _append_tool_audit,
    _redact_tool_audit_arguments,
)


class PendingChoiceInterrupt(Exception):
    """工具循环中命中 ask_choice → 暂停流、存快照、发 choice_paused 事件、结束当前请求。
    resume-choice 端点从 message.meta.pending_choice 快照恢复工具循环，继续 SSE。"""

    def __init__(self, snapshot: dict):
        self.snapshot = snapshot
        super().__init__("pending_choice")


def extract_ask_choice_batch(tool_calls: list) -> list[dict]:
    """从（可能 parallel 的）tool_calls 里挑出所有合法 ask_choice 参数。"""
    choices: list[dict] = []
    for tc in tool_calls or []:
        if (tc.get("function") or {}).get("name") != "ask_choice":
            continue
        try:
            args = json.loads(tc.get("function", {}).get("arguments") or "{}")
        except Exception:
            args = {}
        q = str(args.get("question") or "").strip()
        opts_raw = args.get("options") or []
        if not isinstance(opts_raw, list):
            opts_raw = []
        opts = [str(x).strip() for x in opts_raw if str(x).strip()][:6]
        multi = bool(args.get("multi") or False)
        if not q or len(opts) < 2:
            continue
        choices.append({
            "tool_call_id": tc.get("id"),
            "question": q,
            "options": opts,
            "multi": multi,
            "answer": None,
        })
    return choices


def _strip_images_for_snapshot(messages: list) -> list:
    """pending_choice 快照瘦身（2026-07-17）：多模态消息里的 base64 图片不进快照。

    快照会整条深拷贝进 message.meta（JSON 列）落库，带图时能到几 MB，
    拖慢消息列表加载。resume 后模型看不到图，用占位文本说明——
    与 vision 降级（_strip_images_from_messages）同语义。"""
    out = copy.deepcopy(messages)
    for message in out:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        parts: list[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "image_url":
                parts.append("（图片已省略：选择卡片暂停期间快照不保存图片，请基于上下文文字继续）")
            elif isinstance(part, dict) and part.get("type") == "text":
                parts.append(str(part.get("text") or ""))
            else:
                parts.append(str(part))
        message["content"] = "\n".join(p for p in parts if p)
    return out


def build_pending_choice_snapshot(
    tool_loop_messages: list,
    assistant_content: str,
    assistant_chars_before_round: int,
    tool_round: int,
    tool_calls_batch: list,
    executor_state: Optional[dict] = None,
) -> dict:
    """打包 message.meta.pending_choice 快照。
    tool_loop_messages 是"当前轮 assistant_tool_message 未 append 前的状态"——
    resume 端点会自己组装本轮 assistant_tool_message + tool_result 塞回去。
    assistant_chars_before_round：本轮开始时 assistant_content 的长度；resume 时
    切分出 planning_text 塞回 assistant_tool_message.content。"""
    return {
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "choices": extract_ask_choice_batch(tool_calls_batch),
        "tool_loop_snapshot": {
            "tool_loop_messages": _strip_images_for_snapshot(tool_loop_messages),
            "assistant_content_len": len(assistant_content),
            "assistant_chars_before_round": assistant_chars_before_round,
            "tool_round": tool_round,
            "tool_calls_batch": copy.deepcopy(tool_calls_batch),
            "executor_state": copy.deepcopy(executor_state or {}),
        },
    }


def build_choice_record_markdown(choices: list) -> str:
    """Build a choice code fence that cannot be closed by question/answer text."""
    if not choices:
        return ""
    body_lines: list[str] = []
    for index, choice in enumerate(choices):
        if index > 0:
            body_lines.append("---")
        question = str(choice.get("question") or "").strip()
        answer = str(choice.get("answer") or "").strip()
        body_lines.append(f"Q: {question}")
        body_lines.append(f"A: {answer}")
    body = "\n".join(body_lines)
    longest_run = max((len(match.group(0)) for match in re.finditer(r"`+", body)), default=0)
    fence = "`" * max(3, longest_run + 1)
    return f"\n\n{fence}choice\n{body}\n{fence}\n\n"


class ChatToolLoopExecutor:
    """核心工具循环。所有累积状态存 self.X（原 producer 里的 nonlocal）。"""

    def __init__(
        self,
        *,
        # === Session 基本信息 ===
        conv_id: str,
        conv_uuid,
        conv,
        user_msg_id: str,
        db,  # AsyncSession

        # === API 配置 ===
        model: str,
        base_url: str,
        api_key: str,
        provider,
        enable_thinking: bool,
        thinking_rules,
        vision_fallback_text: str,

        # === 业务配置 ===
        saved_settings: dict,
        body,
        conversation_project_id,
        streaming_tools: list,
        forced_streaming_tool_name,
        tool_gateway_debug: dict,
        allow_web_search: bool,
        memory_prompt: str,
        runtime,

        # === 累积状态种子（resume 场景） ===
        tool_loop_messages_seed: list,
        tool_round_start: int = 0,
        assistant_content_seed: str = "",
        reasoning_content_seed: str = "",
        event_timeline_seed=None,
        tools_used_seed=None,
        persisted_tool_messages_seed=None,
        drawer_extras_seed=None,
        executor_state_seed=None,
    ):
        # ---- 静态配置 ----
        self.conv_id = conv_id
        self.conv_uuid = conv_uuid
        self.conv = conv
        self.user_msg_id = user_msg_id
        self.db = db
        self.model = model
        self.base_url = base_url
        self.api_key = api_key
        self.provider = provider
        self.enable_thinking = enable_thinking
        self.thinking_rules = thinking_rules
        self.vision_fallback_text = vision_fallback_text
        self.saved_settings = saved_settings
        self.body = body
        self.conversation_project_id = conversation_project_id
        self.streaming_tools = streaming_tools
        self.forced_streaming_tool_name = forced_streaming_tool_name
        self.tool_gateway_debug = tool_gateway_debug
        self.allow_web_search = allow_web_search
        self.memory_prompt = memory_prompt
        self.runtime = runtime

        # ---- 累积状态（原 producer 里的 nonlocal） ----
        self.assistant_content = assistant_content_seed
        self.reasoning_content = reasoning_content_seed
        self.finish_reason = None
        self.saw_done = False
        self.cancelled_by_user = False
        self.stream_chunk_count = 0
        self.memory_tool_status = None
        self.event_timeline = list(event_timeline_seed or [])
        self.tool_loop_messages = list(tool_loop_messages_seed)
        self.tool_round = tool_round_start
        self.tools_used = list(tools_used_seed or [])
        self.persisted_tool_messages = list(persisted_tool_messages_seed or [])
        self.drawer_extras = set(drawer_extras_seed or set())

        # ---- 跨 pause/resume 必须保留的工具循环状态 ----
        state_seed = dict(executor_state_seed or {})
        self.need_final_answer_after_tool = bool(state_seed.get("need_final_answer_after_tool", False))
        self.project_file_search_used = bool(state_seed.get("project_file_search_used", False))
        self.project_file_read_used = bool(state_seed.get("project_file_read_used", False))
        self.project_file_search_count = int(state_seed.get("project_file_search_count", 0) or 0)
        self.project_files_read_ids: set = set(state_seed.get("project_files_read_ids") or [])
        self.moment_comments_read_ids: set = set(state_seed.get("moment_comments_read_ids") or [])
        self.moment_comments_read_count = int(state_seed.get("moment_comments_read_count", 0) or 0)
        self.save_memory_used = bool(state_seed.get("save_memory_used", False))
        self.create_file_used = bool(state_seed.get("create_file_used", False))
        self.force_final_answer_after_empty_tool_followup = bool(state_seed.get("force_final_answer_after_empty_tool_followup", False))

        # ---- 运行时 queue ----
        self.queue: Optional[asyncio.Queue] = None

    def export_resume_state(self) -> dict:
        return {
            "need_final_answer_after_tool": self.need_final_answer_after_tool,
            "project_file_search_used": self.project_file_search_used,
            "project_file_read_used": self.project_file_read_used,
            "project_file_search_count": self.project_file_search_count,
            "project_files_read_ids": sorted(self.project_files_read_ids),
            "moment_comments_read_ids": sorted(self.moment_comments_read_ids),
            "moment_comments_read_count": self.moment_comments_read_count,
            "save_memory_used": self.save_memory_used,
            "create_file_used": self.create_file_used,
            "force_final_answer_after_empty_tool_followup": self.force_final_answer_after_empty_tool_followup,
            "persisted_tool_messages": copy.deepcopy(self.persisted_tool_messages),
            "drawer_extras": sorted(self.drawer_extras),
            "allow_create_file": bool(getattr(self.body, "create_file", False)),
            "force_web_search": bool(getattr(self.body, "force_web_search", False)),
            "worth_remembering": bool(getattr(self.body, "worth_remembering", False)),
            "user_message": str(getattr(self.body, "message", "") or ""),
        }

    # === 下面两个 method 的 body 由 conversations.py 抽取并显式注入依赖 ===

    async def stream_model_once(
        self,
        active_messages,
        tools=None,
        phase: str = "chat_stream",
        suppress_content: bool = False,
        forced_tool_name=None,
    ):
        rt = self.runtime
        VISION_UNSUPPORTED_MODELS = rt.VISION_UNSUPPORTED_MODELS
        _strip_images_from_messages = rt._strip_images_from_messages
        append_memory_tool_hint = rt.append_memory_tool_hint
        provider_needs_split_thinking_tool_round = rt.provider_needs_split_thinking_tool_round
        build_chat_completion_payload = rt.build_chat_completion_payload
        resolve_chat_max_tokens = rt.resolve_chat_max_tokens
        resolve_chat_temperature = rt.resolve_chat_temperature
        iter_chat_completion_stream_lines = rt.iter_chat_completion_stream_lines
        CANCELLED_CONVERSATION_STREAMS = rt.CANCELLED_CONVERSATION_STREAMS
        looks_like_tool_syntax = rt.looks_like_tool_syntax
        merge_tool_call_delta = rt.merge_tool_call_delta
        looks_like_tool_syntax_prefix = rt.looks_like_tool_syntax_prefix
        parse_dsml_tool_calls = rt.parse_dsml_tool_calls

        # 该模型已确认不支持视觉时，去图并补降级文本，避免工具循环后续轮反复发图被拒
        if (self.model, self.base_url) in VISION_UNSUPPORTED_MODELS:
            active_messages = _strip_images_from_messages(active_messages, fallback_text=self.vision_fallback_text)

        tool_calls_by_index: dict[int, dict] = {}
        create_file_early_started: set[int] = set()
        ask_choice_early_started: set[int] = set()
        tool_pass_content_buffer: list[str] = []
        suppressed_content_parts: list[str] = []
        local_finish_reason = None

        active_messages_for_payload = active_messages
        if tools and any((tool.get("function") or {}).get("name") == "save_memory" for tool in tools):
            latest_user_text = ""
            for message in reversed(active_messages):
                if message.get("role") == "user":
                    latest_user_text = str(message.get("content") or "")
                    break
            active_messages_for_payload = append_memory_tool_hint(
                active_messages,
                latest_user_text,
                force=bool(self.body.worth_remembering),
            )
        tool_round_enable_thinking = self.enable_thinking
        if (
            tools
            and self.enable_thinking
            and provider_needs_split_thinking_tool_round(self.model, self.base_url)
        ):
            tool_round_enable_thinking = False
            print(
                f"[chat_stream] disabled thinking payload for DeepSeek tool round "
                f"conv_id={self.conv_id} model={self.model}"
            )

        chat_payload = build_chat_completion_payload(
            self.model,
            active_messages_for_payload,
            max_tokens=resolve_chat_max_tokens(self.saved_settings, self.model, self.base_url),
            temperature=resolve_chat_temperature(self.saved_settings, self.model, self.base_url),
            stream=True,
            enable_thinking=tool_round_enable_thinking,
            base_url=self.base_url,
            thinking_rules=self.thinking_rules,
        )
        if tools:
            chat_payload["tools"] = tools
            if forced_tool_name:
                chat_payload["tool_choice"] = {
                    "type": "function",
                    "function": {"name": forced_tool_name},
                }
            else:
                chat_payload["tool_choice"] = "auto"

        async for line in iter_chat_completion_stream_lines(
            base_url=self.base_url,
            api_key=self.api_key,
            payload=chat_payload,
            has_started=lambda: bool(self.assistant_content or self.reasoning_content),
            log_prefix=phase,
            conv_id=self.conv_id,
            vision_fallback_key=(self.model, self.base_url),
            vision_fallback_text=self.vision_fallback_text,
        ):
            if self.conv_id in CANCELLED_CONVERSATION_STREAMS:
                self.cancelled_by_user = True
                print(f"[chat_stream] producer self.cancelled_by_user conv_id={self.conv_id} assistant_chars={len(self.assistant_content)} reasoning_chars={len(self.reasoning_content)}")
                break

            line = line.strip()
            if not line or not line.startswith("data:"):
                continue

            data = line[5:].strip()
            if data == "[DONE]":
                self.saw_done = True
                break

            try:
                parsed = json.loads(data)
            except json.JSONDecodeError:
                continue

            choices = parsed.get("choices") or []
            if not choices:
                continue
            choice = choices[0] or {}
            choice_finish_reason = choice.get("finish_reason")
            if choice_finish_reason:
                self.finish_reason = choice_finish_reason
                local_finish_reason = choice_finish_reason

            delta = choice.get("delta", {}) or {}
            if delta.get("tool_calls"):
                merge_tool_call_delta(tool_calls_by_index, delta.get("tool_calls") or [])
                for _idx, _tc in tool_calls_by_index.items():
                    if (_tc.get("function") or {}).get("name") == "create_file" and _idx not in create_file_early_started:
                        create_file_early_started.add(_idx)
                        await self.queue.put({"type": "tool_status", "tool": "create_file", "status": "start", "label": "Creating file...", "round": self.tool_round})
                    if (_tc.get("function") or {}).get("name") == "ask_choice" and _idx not in ask_choice_early_started:
                        ask_choice_early_started.add(_idx)
                        await self.queue.put({"type": "tool_status", "tool": "ask_choice", "status": "start", "label": "Preparing choice...", "round": self.tool_round})

            reason_piece = (
                delta.get("reasoning_content")
                or delta.get("reasoning")
                or delta.get("reasoning_text")
                or ""
            )
            content_piece = delta.get("content") or ""
            if content_piece and looks_like_tool_syntax(content_piece) and not tools:
                print(f"[chat_stream] suppressed tool syntax content conv_id={self.conv_id}")
                content_piece = ""

            if reason_piece and not suppress_content:
                self.reasoning_content += reason_piece
                self.stream_chunk_count += 1
                # 思考链也编进事件时间线(按发生顺序)，修复「工具调用后的新思考被并回顶部旧思考」。
                if self.event_timeline and self.event_timeline[-1].get("t") == "reasoning":
                    self.event_timeline[-1]["text"] += reason_piece
                else:
                    self.event_timeline.append({"t": "reasoning", "text": reason_piece})
                await self.queue.put({"type": "reasoning", "text": reason_piece})

            if content_piece:
                if suppress_content:
                    suppressed_content_parts.append(content_piece)
                    continue
                if tools:
                    # Adaptive DSML guard.
                    #
                    # Original codex patch held the buffer until it
                    # exceeded GUARD_CHARS (120), which destroyed the
                    # streaming feel for any tools-enabled call (every
                    # call before tool_calls was decided ran this path,
                    # even when the self.model never called a tool).
                    #
                    # New behavior: hold only on real DSML suspicion.
                    tool_pass_content_buffer.append(content_piece)
                    buffered_text = "".join(tool_pass_content_buffer)
                    if looks_like_tool_syntax(buffered_text):
                        # Confirmed DSML in progress — keep swallowing.
                        # Final flush will parse it as a tool call.
                        continue
                    if looks_like_tool_syntax_prefix(buffered_text):
                        # Ambiguous prefix (e.g. just saw "<｜") —
                        # keep buffering a few more tokens to decide.
                        continue
                    # Not DSML and not a suspicious prefix → release
                    # the whole buffer right now, zero tail delay.
                    self.assistant_content += buffered_text
                    self.stream_chunk_count += 1
                    await self.queue.put({"type": "content", "text": buffered_text})
                    if self.event_timeline and self.event_timeline[-1]["t"] == "text":
                        self.event_timeline[-1]["text"] += buffered_text
                    else:
                        self.event_timeline.append({"t": "text", "text": buffered_text})
                    tool_pass_content_buffer = []
                else:
                    self.assistant_content += content_piece
                    self.stream_chunk_count += 1
                    await self.queue.put({"type": "content", "text": content_piece})
                    if self.event_timeline and self.event_timeline[-1]["t"] == "text":
                        self.event_timeline[-1]["text"] += content_piece
                    else:
                        self.event_timeline.append({"t": "text", "text": content_piece})

            if choice_finish_reason:
                break

        tool_calls = [tool_calls_by_index[index] for index in sorted(tool_calls_by_index)]
        if tools and local_finish_reason == "tool_calls" and not tool_calls:
            print(
                f"[chat_stream] unparsed tool_calls finish conv_id={self.conv_id} "
                f"phase={phase} delta_tool_call_count=0"
            )
            return "unparsed_tool_calls", []
        if suppress_content and not tool_calls:
            suppressed_chars = len("".join(suppressed_content_parts))
            if suppressed_chars:
                print(
                    f"[chat_stream] suppressed tool-planning text conv_id={self.conv_id} "
                    f"phase={phase} chars={suppressed_chars}"
                )
            return local_finish_reason, tool_calls
        if tools and not tool_calls and tool_pass_content_buffer:
            buffered_text = "".join(tool_pass_content_buffer)
            dsml_tool_calls = parse_dsml_tool_calls(buffered_text)
            if dsml_tool_calls:
                return "tool_calls", dsml_tool_calls
            if looks_like_tool_syntax(buffered_text):
                print(f"[chat_stream] suppressed unparsed tool syntax content conv_id={self.conv_id}")
            else:
                self.assistant_content += buffered_text
                self.stream_chunk_count += 1
                await self.queue.put({"type": "content", "text": buffered_text})
                if self.event_timeline and self.event_timeline[-1]["t"] == "text":
                    self.event_timeline[-1]["text"] += buffered_text
                else:
                    self.event_timeline.append({"t": "text", "text": buffered_text})
        return local_finish_reason, tool_calls

    async def run_streaming(self, queue: asyncio.Queue):
        """完整跑一次工具循环 + 最终 no-tools 调用。命中 ask_choice 时 raise PendingChoiceInterrupt。"""
        self.queue = queue
        rt = self.runtime
        STREAM_TOOL_MAX_ROUNDS = rt.STREAM_TOOL_MAX_ROUNDS
        STREAM_PROJECT_LIST_RESULT_ITEM_LIMIT = rt.STREAM_PROJECT_LIST_RESULT_ITEM_LIMIT
        STREAM_MEMORY_SEARCH_RESULT_ITEM_LIMIT = rt.STREAM_MEMORY_SEARCH_RESULT_ITEM_LIMIT
        STREAM_TOOL_RESULT_ITEM_LIMIT = rt.STREAM_TOOL_RESULT_ITEM_LIMIT
        fold_tool_messages_for_final_call = rt.fold_tool_messages_for_final_call
        run_web_fetch_tool = rt.run_web_fetch_tool
        compact_memory_tool_result_for_stream = rt.compact_memory_tool_result_for_stream
        run_web_search_tool_for_stream = rt.run_web_search_tool_for_stream
        search_drawer_tools = rt.search_drawer_tools
        streaming_memory_tool_timeout = rt.streaming_memory_tool_timeout
        provider_needs_split_thinking_tool_round = rt.provider_needs_split_thinking_tool_round

        if not self.streaming_tools and not self.cancelled_by_user:
            final_messages = (
                fold_tool_messages_for_final_call(self.tool_loop_messages)
                if self.need_final_answer_after_tool
                else self.tool_loop_messages
            )
            await self.stream_model_once(
                final_messages,
                tools=None,
                phase="chat_stream_no_tools",
            )
            return
        while self.streaming_tools and not self.cancelled_by_user and self.tool_round < STREAM_TOOL_MAX_ROUNDS:
            self.tool_round += 1
            active_streaming_tools = build_streaming_memory_tools(
                has_project=bool(self.conversation_project_id),
                profile_user_name=self.saved_settings.get("profile_user_name"),
                profile_assistant_name=self.saved_settings.get("profile_assistant_name"),
                allow_create_file=bool(self.body.create_file),
                allow_web_search=self.allow_web_search,
                extra_tools=self.drawer_extras,
            )
            if self.save_memory_used:
                active_streaming_tools = [
                    tool for tool in active_streaming_tools
                    if (tool.get("function") or {}).get("name") != "save_memory"
                ]
            if self.create_file_used:
                active_streaming_tools = [
                    tool for tool in active_streaming_tools
                    if (tool.get("function") or {}).get("name") != "create_file"
                ]
            phase = "chat_stream" if self.tool_round == 1 else f"chat_stream_tool_round_{self.tool_round}"
            active_tool_names = {
                tool.get("function", {}).get("name")
                for tool in active_streaming_tools
            }
            if self.body.force_web_search and self.tool_round == 1:
                active_streaming_tools = [
                    tool for tool in active_streaming_tools
                    if (tool.get("function") or {}).get("name") == "web_search"
                ]
                active_tool_names = {
                    tool.get("function", {}).get("name")
                    for tool in active_streaming_tools
                }
            forced_tool_for_round = (
                "save_memory"
                if self.body.worth_remembering
                and self.tool_round == 1
                and "save_memory" in active_tool_names
                else None
            )
            if (
                self.body.force_web_search
                and self.tool_round == 1
                and "web_search" in active_tool_names
                and forced_tool_for_round is None
            ):
                forced_tool_for_round = "web_search"
            if self.body.force_web_search:
                print(
                    f"[chat_stream] force_web_search conv_id={self.conv_id} round={self.tool_round} "
                    f"forced_tool={forced_tool_for_round!r} "
                    f"web_available={'web_search' in active_tool_names}"
                )
            active_messages_for_round = self.tool_loop_messages
            if self.need_final_answer_after_tool:
                active_messages_for_round = fold_tool_messages_for_final_call(self.tool_loop_messages)
                print(
                    f"[chat_stream] folded tool messages for planning call "
                    f"conv_id={self.conv_id} round={self.tool_round} "
                    f"before={len(self.tool_loop_messages)} after={len(active_messages_for_round)}"
                )

            assistant_chars_before_round = len(self.assistant_content)
            suppress_tool_planning_text = bool(
                self.need_final_answer_after_tool
                and self.enable_thinking
                and provider_needs_split_thinking_tool_round(self.model, self.base_url)
            )
            finish_reason_for_round, tool_calls = await self.stream_model_once(
                active_messages_for_round,
                tools=active_streaming_tools or None,
                phase=phase,
                suppress_content=suppress_tool_planning_text,
                forced_tool_name=forced_tool_for_round,
            )
            assistant_chars_added_round = len(self.assistant_content) - assistant_chars_before_round

            if not (
                finish_reason_for_round == "tool_calls"
                and tool_calls
                and not self.cancelled_by_user
            ):
                if finish_reason_for_round == "length" and not self.cancelled_by_user:
                    _trunc_tool = ((tool_calls[0].get("function") or {}).get("name")) if tool_calls else None
                    _trunc_is_file = _trunc_tool == "create_file"
                    if _trunc_tool:
                        await self.queue.put({
                            "type": "tool_status",
                            "tool": _trunc_tool,
                            "status": "error",
                            "label": "Output truncated",
                            "message": "输出因达到长度上限被截断" + ("，文件未能完整生成" if _trunc_is_file else ""),
                            "round": self.tool_round,
                        })
                        self.event_timeline.append({"t": "tool", "tool": _trunc_tool, "status": "error", "label": "Output truncated", "round": self.tool_round})
                    self.assistant_content += "\n\n（⚠️ " + ("文件因达到单次输出长度上限被截断，没能完整生成" if _trunc_is_file else "内容因达到单次输出长度上限被截断") + "。）"
                if self.need_final_answer_after_tool and not self.cancelled_by_user and assistant_chars_added_round <= 0:
                    self.force_final_answer_after_empty_tool_followup = True
                    print(
                        f"[chat_stream] empty tool-followup round conv_id={self.conv_id} "
                        f"round={self.tool_round} finish_reason={finish_reason_for_round!r}; "
                        "switching to final no-tools answer"
                    )
                else:
                    self.need_final_answer_after_tool = False
                break

            tool_call = tool_calls[0]
            function = tool_call.get("function") or {}
            tool_name = function.get("name")
            raw_args = function.get("arguments") or "{}"

            try:
                tool_args = json.loads(raw_args)
            except Exception:
                tool_args = {}

            if self.body.force_web_search and self.tool_round == 1 and tool_name != "web_search":
                original_tool_name = tool_name
                original_args = tool_args if isinstance(tool_args, dict) else {}
                query = str(original_args.get("query") or "").strip() or self.body.message
                tool_name = "web_search"
                tool_args = {"query": query, "max_results": 5, "search_depth": "basic"}
                print(
                    f"[chat_stream] remapped forced web search tool "
                    f"conv_id={self.conv_id} original_tool={original_tool_name!r} query={query!r}"
                )

            if tool_name == "save_memory":
                self.save_memory_used = True
            elif tool_name == "create_file":
                self.create_file_used = True
            if tool_name not in active_tool_names:
                tool_args = {}

            if tool_name == "read_moment_comments":
                moment_id_arg = str(tool_args.get("moment_id") or "").strip()
                if not moment_id_arg:
                    tool_args = {"moment_id": None, "limit": 0, "_skip_reason": "moment_id_required"}
                elif moment_id_arg in self.moment_comments_read_ids:
                    tool_args = {"moment_id": moment_id_arg, "limit": 0, "_skip_reason": "moment_comments_already_read"}
                elif self.moment_comments_read_count >= 3:
                    tool_args = {"moment_id": moment_id_arg, "limit": 0, "_skip_reason": "moment_comments_read_limit"}
                elif isinstance(tool_args.get("limit"), int):
                    tool_args["limit"] = max(1, min(tool_args["limit"], 30))
                else:
                    tool_args["limit"] = 10
            elif tool_name == "read_project_file":
                tool_args.pop("limit", None)
            elif tool_name == "web_search":
                if not str(tool_args.get("query") or "").strip():
                    tool_args["query"] = self.body.message
                if isinstance(tool_args.get("max_results"), int):
                    tool_args["max_results"] = max(1, min(tool_args["max_results"], 10))
                else:
                    tool_args["max_results"] = 5
                if tool_args.get("search_depth") not in {"basic", "advanced"}:
                    tool_args["search_depth"] = "basic"
            elif tool_name == "web_fetch":
                if isinstance(tool_args.get("max_chars"), int):
                    tool_args["max_chars"] = max(500, min(tool_args["max_chars"], 12000))
                else:
                    tool_args["max_chars"] = 6000
            elif tool_name == "get_projects":
                if isinstance(tool_args.get("limit"), int):
                    tool_args["limit"] = max(1, min(tool_args["limit"], STREAM_PROJECT_LIST_RESULT_ITEM_LIMIT))
                else:
                    tool_args["limit"] = STREAM_PROJECT_LIST_RESULT_ITEM_LIMIT
            elif tool_name == "create_file":
                tool_args["conversation_id"] = str(self.conv_id)
                if self.conversation_project_id:
                    tool_args["project_id"] = str(self.conversation_project_id)
                else:
                    tool_args["save_to_project"] = False
                    tool_args.pop("project_id", None)
            elif tool_name == "summarize_conversation":
                tool_args["conversation_id"] = str(self.conv_id)
            else:
                tool_result_limit = STREAM_MEMORY_SEARCH_RESULT_ITEM_LIMIT if tool_name in {"search_memory", "recall_memory_source"} else STREAM_TOOL_RESULT_ITEM_LIMIT
                if isinstance(tool_args.get("limit"), int):
                    tool_args["limit"] = max(1, min(tool_args["limit"], tool_result_limit))
                else:
                    tool_args["limit"] = tool_result_limit

            if tool_name == "get_diary":
                user_text = self.body.message or ""
                user_has_year = bool(re.search(r"20\d{2}", user_text))
                user_month_day = re.search(r"(?<!\d)(\d{1,2})月(\d{1,2})日?", user_text)
                if user_month_day and not user_has_year:
                    month, day = user_month_day.groups()
                    current_year = datetime.now(timezone(timedelta(hours=8))).year
                    inferred_date = f"{current_year:04d}-{int(month):02d}-{int(day):02d}"
                    tool_args["start_date"] = inferred_date
                    tool_args["end_date"] = inferred_date
                    if re.fullmatch(r"\s*20\d{2}-\d{1,2}-\d{1,2}\s*", str(tool_args.get("query") or "")):
                        tool_args["query"] = None
                    print(
                        f"[streaming_tool] normalized diary date from user text "
                        f"conv_id={self.conv_id} date={inferred_date}"
                    )

            if self.conversation_project_id:
                tool_args["project_id"] = self.conversation_project_id

            if tool_name == "save_memory":
                tool_args["source_conversation_id"] = str(self.conv_id)
                tool_args["source_id"] = self.user_msg_id

            if tool_name == "summarize_conversation":
                tool_args["conversation_id"] = str(self.conv_id)
                tool_args.pop("project_id", None)

            if tool_name == "create_moment":
                tool_args["dry_run"] = False
                tool_args["source_type"] = "proactive"
                tool_args["visibility"] = "private"
                if self.conversation_project_id:
                    tool_args["scope"] = "project"
                    tool_args["project_id"] = self.conversation_project_id
                else:
                    tool_args["scope"] = "daily"
                    tool_args["project_id"] = None

            if tool_name == "add_annotation":
                tool_args["dry_run"] = False  # C1-C: force real write in streaming flows

            print(
                f"[streaming_tool] start conv_id={self.conv_id} round={self.tool_round} "
                f"tool={tool_name} args={_redact_tool_audit_arguments(tool_args)}"
            )
            _append_tool_audit({
                "conversation_id": self.conv_id,
                "round": self.tool_round,
                "tool": tool_name,
                "arguments": tool_args,
                "ok": None,
                "error": None,
                "dry_run_writes": True,
                "tool_mode": "streaming_search_only",
                "result_preview": "started",
            })
            self.memory_tool_status = {
                "tool": tool_name,
                "status": "start",
                "label": "Searching memory..." if tool_name == "search_memory" else "Reading memory source..." if tool_name == "recall_memory_source" else "Saving memory..." if tool_name == "save_memory" else "Posting moment..." if tool_name == "create_moment" else "Creating file..." if tool_name == "create_file" else "Updating summary..." if tool_name == "summarize_conversation" else "Checking projects..." if tool_name == "get_projects" else "Searching moments..." if tool_name == "search_moments" else "Reading moment comments..." if tool_name == "read_moment_comments" else "Searching project files..." if tool_name == "search_project_files" else "Reading project file..." if tool_name == "read_project_file" else "Searching the web..." if tool_name == "web_search" else "Reading webpage..." if tool_name == "web_fetch" else "Searching summaries..." if tool_name == "search_summary" else "Reading console..." if tool_name == "get_daily_signals" else "Reading diary..." if tool_name == "get_diary" else "Checking bookshelf..." if tool_name == "list_books" else "Searching highlights..." if tool_name == "search_annotations" else "Highlighting..." if tool_name == "add_annotation" else "Searching tools..." if tool_name == "search_tools" else "Using tool...",
                "arguments": tool_args,
                "round": self.tool_round,
            }
            await self.queue.put({"type": "tool_status", **self.memory_tool_status})

            tool_payload = {
                "ok": False,
                "error": "tool_not_run",
                "tool": tool_name,
            }
            try:
                if tool_name not in active_tool_names:
                    tool_payload = {"ok": False, "error": f"tool_not_available_in_this_round: {tool_name}", "tool": tool_name}
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "error",
                        "label": "Tool not available",
                        "message": f"Tool not available in this round: {tool_name}",
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({"t": "tool", "tool": tool_name, "status": "error", "label": self.memory_tool_status["label"], "round": self.tool_round})
                elif tool_name == "read_project_file" and tool_args.get("file_id") and str(tool_args.get("file_id")) in self.project_files_read_ids:
                    tool_payload = {
                        "ok": False,
                        "error": "file_already_read",
                        "tool": tool_name,
                        "count": 0,
                        "returned_count": 0,
                        "items": [],
                        "reason": "file_already_read",
                    }
                    print(f"[streaming_tool] skipped duplicate project file read conv_id={self.conv_id} round={self.tool_round} file_id={tool_args.get('file_id')}")
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "error",
                        "label": "Project file already read",
                        "message": "This project file was already read in this response.",
                        "count": 0,
                        "returned_count": 0,
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({"t": "tool", "tool": tool_name, "status": "error", "label": self.memory_tool_status["label"], "count": 0, "returned_count": 0, "round": self.tool_round})
                elif tool_name == "read_moment_comments" and tool_args.get("_skip_reason"):
                    tool_payload = {
                        "ok": False,
                        "error": tool_args.get("_skip_reason"),
                        "tool": tool_name,
                        "count": 0,
                        "returned_count": 0,
                        "items": [],
                        "reason": tool_args.get("_skip_reason"),
                    }
                    print(
                        f"[streaming_tool] skipped moment comments read conv_id={self.conv_id} "
                        f"round={self.tool_round} moment_id={tool_args.get('moment_id')} "
                        f"reason={tool_args.get('_skip_reason')}"
                    )
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "error",
                        "label": "Moment comments skipped",
                        "message": str(tool_args.get("_skip_reason") or "Moment comments read skipped."),
                        "count": 0,
                        "returned_count": 0,
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({"t": "tool", "tool": tool_name, "status": "error", "label": self.memory_tool_status["label"], "count": 0, "returned_count": 0, "round": self.tool_round})
                elif tool_name in {"web_search", "web_fetch"}:
                    # SSE 断连缩小版修法（2026-07-17）：这两个工具直接吃请求级 db session，
                    # 客户端断连后 FastAPI 会关闭它，而 detached producer 仍在续跑，
                    # 走到这里就报 session closed——改为每次现开独立短命 session（只读设置）。
                    if tool_name == "web_fetch":
                        async with AsyncSessionLocal() as web_tool_db:
                            raw_payload = await asyncio.wait_for(
                                run_web_fetch_tool(web_tool_db, tool_args),
                                timeout=20.0,
                            )
                        tool_payload = compact_memory_tool_result_for_stream(raw_payload, tool_name=tool_name)
                    else:
                        async with AsyncSessionLocal() as web_tool_db:
                            raw_payload = await asyncio.wait_for(
                                run_web_search_tool_for_stream(
                                    web_tool_db,
                                    str(tool_args.get("query") or self.body.message),
                                    tool_args.get("max_results"),
                                    str(tool_args.get("search_depth") or "basic"),
                                ),
                                timeout=35.0,
                            )
                        tool_payload = compact_memory_tool_result_for_stream(raw_payload, tool_name=tool_name)
                    print(f"[streaming_tool] done conv_id={self.conv_id} round={self.tool_round} tool={tool_name} count={tool_payload.get('count', 0)} returned={tool_payload.get('returned_count', 0)}")
                    _append_tool_audit({
                        "conversation_id": self.conv_id,
                        "round": self.tool_round,
                        "tool": tool_name,
                        "arguments": tool_args,
                        "ok": bool(tool_payload.get("ok", True)),
                        "error": tool_payload.get("error"),
                        "dry_run_writes": True,
                        "tool_mode": "streaming_search_only",
                        "result_preview": json.dumps(tool_payload, ensure_ascii=False)[:500],
                    })
                    web_label_ok = "Webpage read" if tool_name == "web_fetch" else "Web search completed"
                    web_label_fail = "Web fetch failed" if tool_name == "web_fetch" else "Web search failed"
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "done" if tool_payload.get("ok", True) else "error",
                        "label": web_label_ok if tool_payload.get("ok", True) else web_label_fail,
                        "count": tool_payload.get("count", 0),
                        "returned_count": tool_payload.get("returned_count", 0),
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({"t": "tool", "tool": tool_name, "status": self.memory_tool_status["status"], "label": self.memory_tool_status["label"], "count": self.memory_tool_status.get("count"), "returned_count": self.memory_tool_status.get("returned_count"), "round": self.tool_round})
                elif tool_name == "search_tools":
                    # ⑩ 工具抽屉：不调 MCP、不落库；关键词匹配抽屉工具，加进 self.drawer_extras 让下一轮暴露
                    _kw = str(tool_args.get("keyword") or "").strip()
                    _drawer_matched = search_drawer_tools(_kw, has_project=bool(self.conversation_project_id))
                    _drawer_names = [m["name"] for m in _drawer_matched]
                    self.drawer_extras.update(_drawer_names)
                    _drawer_ok = bool(_drawer_matched)
                    tool_payload = {
                        "ok": _drawer_ok,
                        "reason": "found" if _drawer_ok else "no_match",
                        "keyword": _kw,
                        "matched_tools": _drawer_matched,
                        "count": len(_drawer_matched),
                        "returned_count": len(_drawer_matched),
                        "message": (
                            f"命中 {len(_drawer_matched)} 个工具：{_drawer_names}。下一轮它们会出现在你的 tool list 里，可以直接调用。"
                            if _drawer_ok else
                            f"关键词 \"{_kw}\" 没匹配到抽屉里的工具。换个更具体的中文描述再试，比如\"划线\"、\"读朋友圈评论\"、\"生成摘要\"。"
                        ),
                    }
                    self.memory_tool_status = {
                        "tool": "search_tools",
                        "status": "done" if _drawer_ok else "error",
                        "label": "Tools found" if _drawer_ok else "No tools matched",
                        "count": len(_drawer_matched),
                        "returned_count": len(_drawer_matched),
                        "round": self.tool_round,
                        "keyword": _kw,
                        "matched": _drawer_names,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({
                        "t": "tool",
                        "tool": "search_tools",
                        "status": self.memory_tool_status["status"],
                        "label": self.memory_tool_status["label"],
                        "count": len(_drawer_matched),
                        "returned_count": len(_drawer_matched),
                        "round": self.tool_round,
                        "keyword": _kw,
                        "matched": _drawer_names,
                    })
                elif tool_name == "ask_choice":
                    # 选择卡片：不调 MCP、不落库；只把 question/options/multi 塞进 timeline+tool_status
                    # 后续通用代码自动把 tool_payload 塞进 self.tool_loop_messages 让模型看"卡片已展示，请结束本轮"
                    _q = str(tool_args.get("question") or "").strip()
                    _opts_raw = tool_args.get("options") or []
                    if not isinstance(_opts_raw, list):
                        _opts_raw = []
                    _opts = [str(x).strip() for x in _opts_raw if str(x).strip()][:6]
                    _multi = bool(tool_args.get("multi") or False)
                    _choice_ok = bool(_q and len(_opts) >= 2)
                    tool_payload = {
                        "ok": _choice_ok,
                        "displayed": _choice_ok,
                        "count": 1 if _choice_ok else 0,
                        "returned_count": 1 if _choice_ok else 0,
                        "question": _q,
                        "options": _opts,
                        "multi": _multi,
                        "message": (
                            "选择卡片已成功推送到用户界面（displayed=true）。用户会在下一条消息里给出选择或自由回答。请立即结束本轮生成——只需简短一句收尾或直接结束；不要再次调用 ask_choice；不要替用户作答。"
                            if _choice_ok else
                            "选择卡片参数无效（question 为空或 options 少于 2 项），未展示。请根据情况直接用文字继续回答。"
                        ),
                    }
                    self.memory_tool_status = {
                        "tool": "ask_choice",
                        "status": "done" if _choice_ok else "error",
                        "label": "Choice sent" if _choice_ok else "Choice failed",
                        "count": 1 if _choice_ok else 0,
                        "returned_count": 1 if _choice_ok else 0,
                        "round": self.tool_round,
                        "question": _q,
                        "options": _opts,
                        "multi": _multi,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({
                        "t": "tool",
                        "tool": "ask_choice",
                        "status": self.memory_tool_status["status"],
                        "label": self.memory_tool_status["label"],
                        "round": self.tool_round,
                        "question": _q,
                        "options": _opts,
                        "multi": _multi,
                    })
                    # === 方案乙暂停：只暂停纯 ask_choice 且全部参数有效的批次 ===
                    _pause_choices = extract_ask_choice_batch(tool_calls)
                    _pause_batch_valid = bool(tool_calls) and len(_pause_choices) == len(tool_calls)
                    if _pause_batch_valid:
                        for _extra_tc in tool_calls[1:]:
                            try:
                                _extra_args = json.loads(_extra_tc.get("function", {}).get("arguments") or "{}")
                            except Exception:
                                _extra_args = {}
                            _pq = str(_extra_args.get("question") or "").strip()
                            _popts_raw = _extra_args.get("options") or []
                            if not isinstance(_popts_raw, list):
                                _popts_raw = []
                            _popts = [str(x).strip() for x in _popts_raw if str(x).strip()][:6]
                            _pmulti = bool(_extra_args.get("multi") or False)
                            _pstatus = {
                                "tool": "ask_choice", "status": "done", "label": "Choice sent",
                                "count": 1, "returned_count": 1, "round": self.tool_round,
                                "question": _pq, "options": _popts, "multi": _pmulti,
                            }
                            await self.queue.put({"type": "tool_status", **_pstatus})
                            self.event_timeline.append({
                                "t": "tool", "tool": "ask_choice", "status": "done",
                                "label": "Choice sent", "round": self.tool_round,
                                "question": _pq, "options": _popts, "multi": _pmulti,
                            })
                        raise PendingChoiceInterrupt(build_pending_choice_snapshot(
                            tool_loop_messages=self.tool_loop_messages,
                            assistant_content=self.assistant_content,
                            assistant_chars_before_round=assistant_chars_before_round,
                            tool_round=self.tool_round,
                            tool_calls_batch=tool_calls,
                            executor_state=self.export_resume_state(),
                        ))
                elif tool_name in {"search_memory", "recall_memory_source", "save_memory", "create_moment", "get_projects", "search_moments", "read_moment_comments", "search_project_files", "read_project_file", "search_summary", "summarize_conversation", "get_diary", "create_file", "get_daily_signals", "list_books", "search_annotations", "add_annotation"}:
                    result = await asyncio.wait_for(memory_mcp.call_tool(tool_name, tool_args), timeout=streaming_memory_tool_timeout(tool_name))
                    raw_payload = result[1] if isinstance(result, tuple) and len(result) > 1 else result
                    tool_payload = compact_memory_tool_result_for_stream(
                        raw_payload,
                        profile_user_name=(self.saved_settings or {}).get("profile_user_name"),
                        profile_assistant_name=(self.saved_settings or {}).get("profile_assistant_name"),
                        tool_name=tool_name,
                    )
                    if tool_name == "search_moments":
                        actionable = []
                        for item in tool_payload.get("items") or []:
                            if (
                                isinstance(item, dict)
                                and item.get("source") == "moment"
                                and item.get("id")
                                and int(item.get("comment_count") or 0) > 0
                            ):
                                actionable.append(str(item.get("id")))
                        if actionable:
                            tool_payload["must_read_comments_before_answer"] = True
                            tool_payload["comment_read_instruction"] = (
                                "用户正在询问朋友圈评论区。不要只根据朋友圈正文或评论数回答；"
                                "请先调用 read_moment_comments，moment_id 可从 items[].id 选择。"
                            )
                            tool_payload["recommended_comment_moment_ids"] = actionable[:3]
                        else:
                            tool_payload["must_read_comments_before_answer"] = False
                    if tool_name == "read_moment_comments":
                        if int(tool_payload.get("returned_count") or tool_payload.get("count") or 0) > 0:
                            self.moment_comments_read_count += 1
                            if tool_args.get("moment_id"):
                                self.moment_comments_read_ids.add(str(tool_args.get("moment_id")))
                    if tool_name == "read_project_file":
                        if int(tool_payload.get("returned_count") or tool_payload.get("count") or 0) > 0:
                            self.project_file_read_used = True
                        for item in tool_payload.get("items") or []:
                            if isinstance(item, dict) and item.get("source") == "project_file" and item.get("id"):
                                self.project_files_read_ids.add(str(item.get("id")))
                    tool_ok = bool(tool_payload.get("ok", True))
                    print(f"[streaming_tool] done conv_id={self.conv_id} round={self.tool_round} tool={tool_name} count={tool_payload.get('count', 0)} returned={tool_payload.get('returned_count', 0)}")
                    _append_tool_audit({
                        "conversation_id": self.conv_id,
                        "round": self.tool_round,
                        "tool": tool_name,
                        "arguments": tool_args,
                        "ok": tool_ok,
                        "error": tool_payload.get("error"),
                        "dry_run_writes": True,
                        "tool_mode": "streaming_search_only",
                        "result_preview": json.dumps(tool_payload, ensure_ascii=False)[:500],
                    })
                    ok_label = "Memory checked" if tool_name == "search_memory" else "Memory source read" if tool_name == "recall_memory_source" else "Memory saved" if tool_name == "save_memory" else "Moment posted" if tool_name == "create_moment" else "File created" if tool_name == "create_file" else "Summary updated" if tool_name == "summarize_conversation" else "Projects checked" if tool_name == "get_projects" else "Moments checked" if tool_name == "search_moments" else "Moment comments read" if tool_name == "read_moment_comments" else "Project files checked" if tool_name == "search_project_files" else "Project file read" if tool_name == "read_project_file" else "Summaries checked" if tool_name == "search_summary" else "Console checked" if tool_name == "get_daily_signals" else "Diary checked" if tool_name == "get_diary" else "Bookshelf checked" if tool_name == "list_books" else "Highlights checked" if tool_name == "search_annotations" else "Highlighted" if tool_name == "add_annotation" else "Tools found" if tool_name == "search_tools" else "Tool completed"
                    fail_label = "Memory search failed" if tool_name == "search_memory" else "Memory source read failed" if tool_name == "recall_memory_source" else "Memory save failed" if tool_name == "save_memory" else "Moment post failed" if tool_name == "create_moment" else "File creation failed" if tool_name == "create_file" else "Summary update failed" if tool_name == "summarize_conversation" else "Project lookup failed" if tool_name == "get_projects" else "Moment search failed" if tool_name == "search_moments" else "Moment comment read failed" if tool_name == "read_moment_comments" else "Project file search failed" if tool_name == "search_project_files" else "Project file read failed" if tool_name == "read_project_file" else "Summary search failed" if tool_name == "search_summary" else "Console read failed" if tool_name == "get_daily_signals" else "Diary read failed" if tool_name == "get_diary" else "Bookshelf check failed" if tool_name == "list_books" else "Highlight search failed" if tool_name == "search_annotations" else "Highlight failed" if tool_name == "add_annotation" else "Tool search failed" if tool_name == "search_tools" else "Tool failed"
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "done" if tool_ok else "error",
                        "label": ok_label if tool_ok else fail_label,
                        "count": (1 if tool_name == "save_memory" and tool_payload.get("accepted") else 1 if tool_name == "create_moment" and tool_payload.get("ok", True) and tool_payload.get("reason") == "created" else 1 if tool_name == "add_annotation" and tool_payload.get("ok") and tool_payload.get("reason") == "created" else 0 if tool_name in {"save_memory", "create_moment", "add_annotation"} else tool_payload.get("count", 0)),
                        "returned_count": (1 if tool_name == "save_memory" and tool_payload.get("accepted") else 1 if tool_name == "create_moment" and tool_payload.get("ok", True) and tool_payload.get("reason") == "created" else 1 if tool_name == "add_annotation" and tool_payload.get("ok") and tool_payload.get("reason") == "created" else 0 if tool_name in {"save_memory", "create_moment", "add_annotation"} else tool_payload.get("returned_count", 0)),
                        "round": self.tool_round,
                    }
                    if tool_name == "create_file" and tool_ok:
                        for _artk in ("filename", "download_url", "artifact_id", "version", "base_name", "extension", "word_count", "line_count"):
                            _artv = tool_payload.get(_artk)
                            if _artv is not None:
                                self.memory_tool_status[_artk] = _artv
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    _tl_node = {"t": "tool", "tool": tool_name, "status": self.memory_tool_status["status"], "label": self.memory_tool_status["label"], "count": self.memory_tool_status.get("count"), "returned_count": self.memory_tool_status.get("returned_count"), "round": self.tool_round}
                    if tool_name == "create_file" and tool_ok:
                        for _artk in ("filename", "download_url", "artifact_id", "version", "base_name", "extension", "word_count", "line_count"):
                            _artv = tool_payload.get(_artk)
                            if _artv is not None:
                                _tl_node[_artk] = _artv
                    self.event_timeline.append(_tl_node)
                else:
                    tool_payload = {"ok": False, "error": f"unsupported tool {tool_name}"}
                    self.memory_tool_status = {
                        "tool": tool_name,
                        "status": "error",
                        "label": "Tool failed",
                        "message": f"Unsupported tool: {tool_name}",
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                    self.event_timeline.append({"t": "tool", "tool": tool_name, "status": "error", "label": self.memory_tool_status["label"], "round": self.tool_round})
            except PendingChoiceInterrupt:
                raise
            except Exception as exc:
                tool_payload = {"ok": False, "error": repr(exc), "tool": tool_name}
                print(f"[streaming_tool] error conv_id={self.conv_id} round={self.tool_round} tool={tool_name} error={repr(exc)}")
                _append_tool_audit({
                    "conversation_id": self.conv_id,
                    "round": self.tool_round,
                    "tool": tool_name,
                    "arguments": tool_args,
                    "ok": False,
                    "error": repr(exc),
                    "dry_run_writes": True,
                    "tool_mode": "streaming_search_only",
                    "result_preview": json.dumps(tool_payload, ensure_ascii=False)[:500],
                })
                self.memory_tool_status = {
                    "tool": tool_name,
                    "status": "error",
                    "label": "Memory search failed" if tool_name == "search_memory" else "Memory source read failed" if tool_name == "recall_memory_source" else "Memory save failed" if tool_name == "save_memory" else "Moment post failed" if tool_name == "create_moment" else "File creation failed" if tool_name == "create_file" else "Summary update failed" if tool_name == "summarize_conversation" else "Project lookup failed" if tool_name == "get_projects" else "Moment search failed" if tool_name == "search_moments" else "Moment comment read failed" if tool_name == "read_moment_comments" else "Project file search failed" if tool_name == "search_project_files" else "Project file read failed" if tool_name == "read_project_file" else "Web search failed" if tool_name == "web_search" else "Web fetch failed" if tool_name == "web_fetch" else "Summary search failed" if tool_name == "search_summary" else "Console read failed" if tool_name == "get_daily_signals" else "Diary read failed" if tool_name == "get_diary" else "Bookshelf check failed" if tool_name == "list_books" else "Highlight search failed" if tool_name == "search_annotations" else "Highlight failed" if tool_name == "add_annotation" else "Tool search failed" if tool_name == "search_tools" else "Tool failed",
                    "message": "Memory tool failed; continuing.",
                    "round": self.tool_round,
                }
                await self.queue.put({"type": "tool_status", **self.memory_tool_status})
                self.event_timeline.append({"t": "tool", "tool": tool_name, "status": "error", "label": self.memory_tool_status["label"], "round": self.tool_round})

            if tool_name == "search_project_files":
                self.project_file_search_count += 1
                if isinstance(tool_payload, dict) and int(tool_payload.get("returned_count") or tool_payload.get("count") or 0) > 0:
                    self.project_file_search_used = True

            self.need_final_answer_after_tool = True

            self.tools_used.append({
                "name": "memory_tool_loop",
                "enabled": True,
                "used": True,
                "mode": "streaming_search_only",
                "round": self.tool_round,
                "result_count": tool_payload.get("count", 0) if isinstance(tool_payload, dict) else 0,
                "returned_count": tool_payload.get("returned_count", 0) if isinstance(tool_payload, dict) else 0,
                "detail": f"流式 MCP {tool_name}",
                "items": [{
                    "name": tool_name,
                    "arguments": tool_args,
                    "result": tool_payload,
                }],
            })

            planning_text_for_tool = self.assistant_content[assistant_chars_before_round:].strip()
            assistant_tool_message = {
                "role": "assistant",
                "content": planning_text_for_tool,
                "tool_calls": tool_calls,
            }
            tool_result_message = {
                "role": "tool",
                "tool_call_id": tool_call.get("id"),
                "name": tool_name,
                "content": json.dumps(tool_payload, ensure_ascii=False),
            }
            self.tool_loop_messages.append(assistant_tool_message)
            self.tool_loop_messages.append(tool_result_message)
            # ask_choice 并行修复：模型一次可能生成 N 个 ask_choice（parallel tool_calls），
            # 上面通用代码只 dispatch 了 tool_calls[0]；给其余每个 ask_choice 补 dispatch+tool_result，
            # 否则模型看到自己的 tool_calls 里只有 1 个有响应，会误判其余失败而重复调用。
            if tool_name == "ask_choice" and len(tool_calls) > 1:
                for _extra_tc in tool_calls[1:]:
                    if (_extra_tc.get("function") or {}).get("name") != "ask_choice":
                        continue
                    try:
                        _extra_args = json.loads(_extra_tc.get("function", {}).get("arguments") or "{}")
                    except Exception:
                        _extra_args = {}
                    _eq = str(_extra_args.get("question") or "").strip()
                    _eopts_raw = _extra_args.get("options") or []
                    if not isinstance(_eopts_raw, list):
                        _eopts_raw = []
                    _eopts = [str(x).strip() for x in _eopts_raw if str(x).strip()][:6]
                    _emulti = bool(_extra_args.get("multi") or False)
                    _eok = bool(_eq and len(_eopts) >= 2)
                    _extra_payload = {
                        "ok": _eok,
                        "displayed": _eok,
                        "count": 1 if _eok else 0,
                        "returned_count": 1 if _eok else 0,
                        "question": _eq,
                        "options": _eopts,
                        "multi": _emulti,
                        "message": ("选择卡片已成功推送到用户界面（displayed=true）。用户会在下一条消息里给出选择或自由回答。请立即结束本轮生成——只需简短一句收尾或直接结束；不要再次调用 ask_choice；不要替用户作答。" if _eok else "选择卡片参数无效（question 为空或 options 少于 2 项），未展示。请根据情况直接用文字继续回答。"),
                    }
                    _extra_status = {
                        "tool": "ask_choice",
                        "status": "done" if _eok else "error",
                        "label": "Choice sent" if _eok else "Choice failed",
                        "count": 1 if _eok else 0,
                        "returned_count": 1 if _eok else 0,
                        "round": self.tool_round,
                        "question": _eq,
                        "options": _eopts,
                        "multi": _emulti,
                    }
                    await self.queue.put({"type": "tool_status", **_extra_status})
                    self.event_timeline.append({
                        "t": "tool",
                        "tool": "ask_choice",
                        "status": _extra_status["status"],
                        "label": _extra_status["label"],
                        "round": self.tool_round,
                        "question": _eq,
                        "options": _eopts,
                        "multi": _emulti,
                    })
                    self.tool_loop_messages.append({
                        "role": "tool",
                        "tool_call_id": _extra_tc.get("id"),
                        "name": "ask_choice",
                        "content": json.dumps(_extra_payload, ensure_ascii=False),
                    })
            # C1-C-2: add_annotation 并行修复：模型一次可能生成 N 个 add_annotation
            # （比如"这两段都好，一起划"）。通用循环只 dispatch tool_calls[0]，
            # 其余没有 tool_result 塞回 → 下轮模型误判失败 → 重复调用/重复划线。
            # 逐个真调 memory_mcp 补塞并推 status/timeline 节点。
            if tool_name == "add_annotation" and len(tool_calls) > 1:
                for _extra_tc in tool_calls[1:]:
                    if (_extra_tc.get("function") or {}).get("name") != "add_annotation":
                        continue
                    try:
                        _extra_args = json.loads(_extra_tc.get("function", {}).get("arguments") or "{}")
                    except Exception:
                        _extra_args = {}
                    _extra_args["dry_run"] = False  # 强制真写
                    try:
                        _extra_result = await asyncio.wait_for(
                            memory_mcp.call_tool("add_annotation", _extra_args),
                            timeout=streaming_memory_tool_timeout("add_annotation"),
                        )
                        _extra_raw = _extra_result[1] if isinstance(_extra_result, tuple) and len(_extra_result) > 1 else _extra_result
                        _extra_payload = compact_memory_tool_result_for_stream(
                            _extra_raw,
                            profile_user_name=(self.saved_settings or {}).get("profile_user_name"),
                            profile_assistant_name=(self.saved_settings or {}).get("profile_assistant_name"),
                            tool_name="add_annotation",
                        )
                    except Exception as _e:
                        _extra_payload = {"ok": False, "error": repr(_e), "tool": "add_annotation"}
                    _extra_ok = bool(_extra_payload.get("ok", False))
                    _extra_created = _extra_ok and _extra_payload.get("reason") == "created"
                    _extra_status = {
                        "tool": "add_annotation",
                        "status": "done" if _extra_ok else "error",
                        "label": "Highlighted" if _extra_created else "Highlight failed",
                        "count": 1 if _extra_created else 0,
                        "returned_count": 1 if _extra_created else 0,
                        "round": self.tool_round,
                    }
                    await self.queue.put({"type": "tool_status", **_extra_status})
                    self.event_timeline.append({
                        "t": "tool",
                        "tool": "add_annotation",
                        "status": _extra_status["status"],
                        "label": _extra_status["label"],
                        "count": _extra_status["count"],
                        "returned_count": _extra_status["returned_count"],
                        "round": self.tool_round,
                    })
                    self.tool_loop_messages.append({
                        "role": "tool",
                        "tool_call_id": _extra_tc.get("id"),
                        "name": "add_annotation",
                        "content": json.dumps(_extra_payload, ensure_ascii=False),
                    })
            # 并行 tool_calls 通用补塞（2026-07-17）：上面只 dispatch tool_calls[0]，
            # ask_choice/add_annotation 各自补过同名 extras；其余没有 tool_result 的
            # tool_call 一律补"未执行"结果，保持协议完整（否则模型误判失败重复调用，
            # 部分 provider 会因缺 tool response 报 400）。不真执行，避免副作用。
            if len(tool_calls) > 1:
                _answered_ids = {tool_call.get("id")}
                if tool_name in {"ask_choice", "add_annotation"}:
                    for _tc in tool_calls[1:]:
                        if (_tc.get("function") or {}).get("name") == tool_name:
                            _answered_ids.add(_tc.get("id"))
                for _tc in tool_calls[1:]:
                    if _tc.get("id") in _answered_ids:
                        continue
                    _skip_name = (_tc.get("function") or {}).get("name") or "unknown"
                    print(f"[streaming_tool] parallel tool_call not executed conv_id={self.conv_id} round={self.tool_round} tool={_skip_name}")
                    self.tool_loop_messages.append({
                        "role": "tool",
                        "tool_call_id": _tc.get("id"),
                        "name": _skip_name,
                        "content": json.dumps({
                            "ok": False,
                            "error": "parallel_tool_call_not_executed",
                            "tool": _skip_name,
                            "message": "一次只执行第一个工具调用，这个调用没有执行。如果仍需要它，请下一轮单独重新调用。",
                        }, ensure_ascii=False),
                    })
            self.persisted_tool_messages.append({
                "role": "assistant",
                "content": planning_text_for_tool,
                "tool_calls": tool_calls,
                "tool_name": tool_name,
                "round": self.tool_round,
            })
            self.persisted_tool_messages.append({
                **tool_result_message,
                "tool_name": tool_name,
                "round": self.tool_round,
            })

            if tool_name in {"save_memory", "create_moment", "create_file", "summarize_conversation"}:
                print(
                    f"[chat_stream] terminal write tool completed conv_id={self.conv_id} "
                    f"round={self.tool_round} tool={tool_name}; switching to final no-tools answer"
                )
                break

            # A strict forced tool is only forced for the first explicit lookup.
            # Later rounds may refine naturally or answer from the gathered context.
            self.forced_streaming_tool_name = None

        if (
            self.streaming_tools
            and not self.cancelled_by_user
            and self.need_final_answer_after_tool
        ):
            final_phase = "chat_stream_after_tool_limit" if self.tool_round >= STREAM_TOOL_MAX_ROUNDS else "chat_stream_after_tool"
            # Fold completed tool-call rounds before the final no-tools
            # answer. This avoids self.provider 400s/tool syntax loops caused by
            # raw assistant(tool_calls) -> tool(result) transcripts while
            # preserving normal streaming during tool-selection rounds.
            folded_messages = fold_tool_messages_for_final_call(self.tool_loop_messages)
            if self.force_final_answer_after_empty_tool_followup:
                fold_reason = "empty_tool_followup"
            elif self.tool_round >= STREAM_TOOL_MAX_ROUNDS:
                fold_reason = "tool_round_limit"
            elif self.moment_comments_read_count > 0:
                fold_reason = "moment_comments_read"
            else:
                fold_reason = "after_tool"
            print(
                f"[chat_stream] folded tool messages for final call "
                f"conv_id={self.conv_id} reason={fold_reason} "
                f"before={len(self.tool_loop_messages)} after={len(folded_messages)}"
            )
            final_messages = folded_messages
            await self.stream_model_once(
                final_messages,
                tools=None,
                phase=final_phase,
            )
