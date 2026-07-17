import asyncio
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.mcp_servers.memory_server import mcp
from app.models.memory import Memory
from app.models.project import Project
from app.models.project_file import ProjectFile
from app.services.memory_tool_loop import run_memory_tool_loop_once


def ok(name: str):
    print(f"OK {name}")


def fail(name: str, detail: str):
    raise RuntimeError(f"FAIL {name}: {detail}")


async def pick_project_file_id(db):
    result = await db.execute(select(ProjectFile.id).limit(1))
    file_id = result.scalar_one_or_none()
    return str(file_id) if file_id else None


async def pick_project_id(db):
    result = await db.execute(select(Project.id).limit(1))
    project_id = result.scalar_one_or_none()
    return str(project_id) if project_id else None


async def memory_exists(db, memory_id: str | None) -> bool:
    if not memory_id:
        return False
    try:
        mem_uuid = uuid.UUID(str(memory_id))
    except ValueError:
        return False
    result = await db.execute(select(Memory).where(Memory.id == mem_uuid))
    return result.scalar_one_or_none() is not None


async def main():
    tools = await mcp.list_tools()
    tool_names = {tool.name for tool in tools}
    expected = {
        "memory_search",
        "search_memory",
        "save_memory",
        "search_summary",
        "get_diary",
        "get_projects",
        "search_project_files",
        "read_project_file",
        "search_moments",
        "create_moment",
        "reply_moment",
    }
    if not expected.issubset(tool_names):
        fail("mcp tools", f"missing {expected - tool_names}")
    ok("mcp tools")

    search_alias = await mcp.call_tool("search_memory", {
        "query": "æŠ€æœ¯æ­¥éª¤åå¥½",
        "project_id": None,
        "limit": 1,
    })
    search_alias_text = str(search_alias)
    if "hybrid_memory_search" not in search_alias_text:
        fail("search_memory hybrid mode", search_alias_text[:300])
    if '"items": []' not in search_alias_text and (
        "match_type" not in search_alias_text or "relevance_score" not in search_alias_text
    ):
        fail("search_memory hybrid fields", search_alias_text[:300])
    ok("search_memory hybrid")

    assistant_name_search = await mcp.call_tool("search_memory", {
        "query": "Sora",
        "project_id": None,
        "limit": 2,
    })
    assistant_name_text = str(assistant_name_search)
    if '"items": []' not in assistant_name_text and '"matched_tokens": []' not in assistant_name_text:
        fail("assistant name stop token", assistant_name_text[:500])
    if '"items": []' not in assistant_name_text and '"keyword_score": 0.0' not in assistant_name_text:
        fail("assistant name keyword score", assistant_name_text[:500])
    ok("assistant name stop token")

    save_alias = await mcp.call_tool("save_memory", {
        "content": "å¥åº·æ£€æŸ¥ dry_runï¼šä¸è¦çœŸå®žå†™å…¥è®°å¿†ã€‚",
        "dry_run": True,
    })
    if '"dry_run": true' not in str(save_alias):
        fail("save_memory dry_run", str(save_alias)[:300])
    ok("save_memory dry_run")

    summary_search = await mcp.call_tool("search_summary", {
        "query": "å¥åº·æ£€æŸ¥",
        "limit": 1,
    })
    if "count" not in str(summary_search):
        fail("search_summary", str(summary_search)[:300])
    ok("search_summary")

    summary_stop_search = await mcp.call_tool("search_summary", {
        "query": "Sora",
        "limit": 2,
    })
    if '"matched_tokens": []' not in str(summary_stop_search):
        fail("search_summary assistant stop token", str(summary_stop_search)[:500])
    ok("search_summary assistant stop token")

    diary_result = await mcp.call_tool("get_diary", {
        "limit": 1,
    })
    if "count" not in str(diary_result):
        fail("get_diary", str(diary_result)[:300])
    ok("get_diary")

    diary_hybrid_result = await mcp.call_tool("get_diary", {
        "query": "æœ€è¿‘å¿ƒæƒ…",
        "entry_type": "daily",
        "limit": 2,
    })
    diary_hybrid_text = str(diary_hybrid_result)
    if "hybrid_diary_search" not in diary_hybrid_text:
        fail("get_diary hybrid mode", diary_hybrid_text[:500])
    if "relevance_score" not in diary_hybrid_text or "recency_score" not in diary_hybrid_text:
        fail("get_diary hybrid fields", diary_hybrid_text[:500])
    ok("get_diary hybrid")

    diary_date_result = await mcp.call_tool("get_diary", {
        "entry_type": "daily",
        "start_date": "2026-05-16",
        "end_date": "2026-05-16",
        "limit": 5,
    })
    diary_date_text = str(diary_date_result)
    if '"start_date": "2026-05-16"' not in diary_date_text or '"end_date": "2026-05-16"' not in diary_date_text:
        fail("get_diary date echo", diary_date_text[:500])
    if "2026-05-17T19:00:00+00:00" in diary_date_text:
        fail("get_diary local date filter", diary_date_text[:500])
    ok("get_diary date filter")

    project_result = await mcp.call_tool("get_projects", {
        "limit": 1,
    })
    if "count" not in str(project_result) and "project_id" not in str(project_result):
        fail("get_projects", str(project_result)[:300])
    ok("get_projects")

    project_file_search = await mcp.call_tool("search_project_files", {
        "query": "å¥åº·æ£€æŸ¥",
        "limit": 1,
    })
    if "count" not in str(project_file_search):
        fail("search_project_files", str(project_file_search)[:300])
    ok("search_project_files")

    async with AsyncSessionLocal() as db:
        project_file_id = await pick_project_file_id(db)

    if project_file_id:
        read_file_result = await mcp.call_tool("read_project_file", {
            "file_id": project_file_id,
            "max_chars": 1000,
        })
        if "content_length" not in str(read_file_result):
            fail("read_project_file", str(read_file_result)[:300])
        ok("read_project_file")
    else:
        print("SKIP read_project_file: no project files")

    moments_result = await mcp.call_tool("search_moments", {
        "limit": 1,
    })
    if "count" not in str(moments_result):
        fail("search_moments", str(moments_result)[:300])
    ok("search_moments")

    create_moment_result = await mcp.call_tool("create_moment", {
        "content": "å¥åº·æ£€æŸ¥ dry_runï¼šè¿™æ¡æœ‹å‹åœˆä¸ä¼šçœŸæ­£å‘å¸ƒã€‚",
        "dry_run": True,
    })
    if '"dry_run": true' not in str(create_moment_result):
        fail("create_moment dry_run", str(create_moment_result)[:300])
    ok("create_moment dry_run")

    async with AsyncSessionLocal() as db:
        search_only = await run_memory_tool_loop_once(
            db,
            "è¯·è®°ä½ï¼šä»¥åŽæ”¹æœåŠ¡å™¨ä»£ç æ—¶ï¼Œæ¯æ¬¡åªç»™æˆ‘ä¸€å°æ®µå‘½ä»¤ã€‚",
            dry_run_writes=True,
            tool_mode="search_only",
            conversation_id="health-search-only",
            audit=True,
        )
        names = [item["name"] for item in search_only["tool_results"]]
        if "save_memory" in names:
            fail("search_only blocks writes", str(names))
        ok("search_only blocks writes")

        full = await run_memory_tool_loop_once(
            db,
            "è¯·è®°ä½ï¼šä»¥åŽå¥åº·æ£€æŸ¥å·¥å…·è°ƒç”¨æ—¶ï¼Œå¿…é¡» dry_runï¼Œä¸è¦å†™å…¥æ­£å¼è®°å¿†ã€‚",
            dry_run_writes=True,
            tool_mode="full_dry_run",
            conversation_id="health-full-dry-run",
            audit=True,
        )
        save_items = [item for item in full["tool_results"] if item["name"] == "save_memory"]

        if not save_items:
            full = await run_memory_tool_loop_once(
                db,
                "è¯·è°ƒç”¨è®°å¿†å·¥å…·è®°ä½è¿™ä¸ªé•¿æœŸåå¥½ï¼šä»¥åŽå¥åº·æ£€æŸ¥å·¥å…·è°ƒç”¨æ—¶ï¼Œå¿…é¡» dry_runï¼Œä¸è¦å†™å…¥æ­£å¼è®°å¿†ã€‚",
                dry_run_writes=True,
                tool_mode="full_dry_run",
                conversation_id="health-full-dry-run-retry",
                audit=True,
            )
            save_items = [item for item in full["tool_results"] if item["name"] == "save_memory"]

        if not save_items:
            fail("full_dry_run save_memory", "no save_memory call")

        created_ids = []
        for item in save_items:
            if '"dry_run": true' not in item["result"]:
                fail("full_dry_run dry_run flag", item["result"][:300])
            try:
                import json
                payload = json.loads(item["result"])
                if payload.get("item"):
                    created_ids.append(payload["item"].get("id"))
            except Exception:
                pass

        for memory_id in created_ids:
            if await memory_exists(db, memory_id):
                fail("full_dry_run no persistence", memory_id)
        ok("full_dry_run save_memory dry-run")

        project_id = await pick_project_id(db)
        if project_id:
            project_result = await run_memory_tool_loop_once(
                db,
                "è¿™ä¸ªé¡¹ç›®é‡Œï¼Œä¸»è§’çš„æ ¸å¿ƒè®¾å®šæ˜¯ä»€ä¹ˆï¼Ÿä½ å…ˆæŸ¥ä¸€ä¸‹è®°å¿†å†å›žç­”ã€‚",
                project_id=project_id,
                dry_run_writes=True,
                tool_mode="search_only",
                conversation_id="health-project-scope",
                audit=True,
            )
            search_items = [item for item in project_result["tool_results"] if item["name"] == "search_memory"]
            if not search_items:
                fail("project scope search", "no search_memory call")
            for item in search_items:
                if item["arguments"].get("project_id") != project_id:
                    fail("project_id forced", str(item["arguments"]))
            ok("project_id forced")
        else:
            print("SKIP project_id forced: no projects")

    text = Path("app/routers/conversations.py").read_text()
    if '@router.post("/{conv_id}/chat/stream")' not in text:
        fail("chat_stream route", "missing decorator")
    if '@router.post("/{conv_id}/chat/tool-loop-test")' not in text:
        fail("tool_loop_test route", "missing decorator")
    ok("routes")

    if "def build_profile_background_prompt" not in text:
        fail("profile background helper", "missing helper")
    if "<profile_background>" not in text:
        fail("profile background tag", "missing tag")
    if "build_contextual_user_content" not in text:
        fail("profile background user context", "missing user-context helper")
    ok("profile background context")

    loop_text = Path("app/services/memory_tool_loop.py").read_text()
    if '"name": "get_projects"' not in loop_text:
        fail("get_projects schema", "missing MEMORY_TOOLS schema")
    if "READ_ONLY_CHAT_TOOL_NAMES" not in loop_text or '"get_projects"' not in loop_text:
        fail("get_projects live policy", "missing read-only live policy")
    ok("get_projects memory tool schema")

    if '"get_projects"' not in text or '"search_project_files"' not in text:
        fail("get_projects execution allowlist", "missing streaming execution allowlist entry")
    if "STREAM_PROJECT_LIST_RESULT_ITEM_LIMIT = 10" not in text:
        fail("get_projects result limit", "missing project-list-specific result limit")
    if 'elif tool_name == "get_projects":' not in text:
        fail("get_projects result limit", "missing project-list-specific runtime limit")
    if '"tool_mode": "project_list"' not in text:
        fail("get_projects compact", "missing project_list compact mode")
    if '"source": "project"' not in text:
        fail("get_projects compact", "missing project source compact item")
    ok("get_projects streaming gateway")

    if '"name": "search_moments"' not in loop_text:
        fail("search_moments schema", "missing MEMORY_TOOLS schema")
    if "READ_ONLY_CHAT_TOOL_NAMES" not in loop_text or '"search_moments"' not in loop_text:
        fail("search_moments live policy", "missing read-only live policy")
    ok("search_moments memory tool schema")

    if '"search_moments"' not in text or '"get_projects"' not in text:
        fail("search_moments execution allowlist", "missing streaming execution allowlist entry")
    if 'source = "moment"' not in text:
        fail("search_moments compact", "missing moment compact source")
    if 'item.get("moment_id")' not in text:
        fail("search_moments compact", "missing moment_id compact id")
    if "source_type" not in text:
        fail("search_moments compact", "missing moment author/source labeling")
    server_text = Path("app/mcp_servers/memory_server.py").read_text()
    if "author: str | None = None" not in server_text:
        fail("search_moments author filter", "missing author parameter")
    if 'Moment.source_type == "manual"' not in server_text or 'Moment.source_type == "proactive"' not in server_text:
        fail("search_moments author filter", "missing source_type filter")
    if '"author": {"type": ["string", "null"]' not in loop_text:
        fail("search_moments author schema", "missing author schema")
    ok("search_moments streaming gateway")

    server_text = Path("app/mcp_servers/memory_server.py").read_text()
    if "async def read_moment_comments" not in server_text:
        fail("read_moment_comments mcp tool", "missing MCP tool")
    if "MomentComment.moment_id == moment_uuid" not in server_text:
        fail("read_moment_comments mcp tool", "missing comment query")
    if '"name": "read_moment_comments"' not in loop_text:
        fail("read_moment_comments schema", "missing MEMORY_TOOLS schema")
    if "READ_ONLY_CHAT_TOOL_NAMES" not in loop_text or '"read_moment_comments"' not in loop_text:
        fail("read_moment_comments live policy", "missing read-only live policy")
    if '"read_moment_comments"' not in text or 'source = "moment_comment"' not in text:
        fail("read_moment_comments compact", "missing execution/compact support")
    if "moment_id_required" not in text:
        fail("read_moment_comments guard", "missing moment_id guard")
    if '"next_tool": "read_moment_comments"' not in text:
        fail("read_moment_comments autonomy", "missing next_tool hint")
    ok("read_moment_comments streaming gateway")


    if "def _extract_local_date_range_from_query" not in server_text:
        fail("read-only date helper", "missing shared query date extraction helper")
    if "def _strip_date_query_words" not in server_text:
        fail("read-only date helper", "missing date-query domain word stripper")
    gateway_text = Path("app/services/memory_gateway.py").read_text()
    if 'ZoneInfo("Asia/Shanghai")' not in gateway_text or "value.astimezone(local_tz).isoformat()" not in gateway_text:
        fail("local time output", "memory tool item timestamps should render in Asia/Shanghai")
    if 'def _local_dt' not in server_text or 'ZoneInfo("Asia/Shanghai")' not in server_text:
        fail("local time output", "MCP tool timestamps should render in Asia/Shanghai")
    for marker in [
        "async def search_memory",
        "async def search_summary",
        "async def search_moments",
        "async def read_moment_comments",
    ]:
        if marker not in server_text:
            fail("read-only date filters", f"missing {marker}")
    if "Memory.created_at.between(start_dt, end_dt)" not in server_text:
        fail("search_memory date filter", "missing Memory.created_at date filter")
    if "Conversation.created_at.between(start_dt, end_dt)" not in server_text:
        fail("search_summary date filter", "missing Conversation.created_at date filter")
    if "Moment.created_at.between(start_dt, end_dt)" not in server_text:
        fail("search_moments date filter", "missing Moment.created_at date filter")
    if "MomentComment.created_at.between(start_dt, end_dt)" not in server_text:
        fail("read_moment_comments date filter", "missing MomentComment.created_at date filter")
    for schema_marker in [
        '"start_date"',
        '"end_date"',
    ]:
        if schema_marker not in loop_text:
            fail("read-only date schema", f"missing schema marker {schema_marker}")
    ok("read-only date filters")

    if '"name": "web_search"' not in loop_text:
        fail("web_search schema", "missing MEMORY_TOOLS schema")
    if "READ_ONLY_CHAT_TOOL_NAMES" not in loop_text or '"web_search"' not in loop_text:
        fail("web_search live policy", "missing read-only live policy")
    if "allow_web_search" not in text and "force_web_search" not in text:
        fail("web_search streaming tools", "missing web search controls")
    if "run_web_search_tool_for_stream" not in text:
        fail("web_search execution", "missing streaming web search runner")
    if 'tool_name == "web_search"' not in text:
        fail("web_search execution", "missing streaming execution branch")
    if '"source": "web"' not in text or '"url": item.get("url")' not in text:
        fail("web_search compact", "missing web source/url compact fields")
    ok("web_search streaming gateway")

    if "regenerate_streaming_search_only" not in text:
        fail("regenerate streaming tools", "missing regenerate tool mode")
    if "regenerate_streaming_tool" not in text:
        fail("regenerate streaming tools", "missing regenerate tool execution logs")
    if "infer_regenerate_tool_focus" not in text or "REGENERATE_INHERIT_TOOL_MAP" not in loop_text:
        fail("regenerate tool inheritance", "missing previous tool focus inheritance")
    if '"read_project_file": "search_project_files"' not in loop_text or '"read_moment_comments": "search_moments"' not in loop_text:
        fail("regenerate tool inheritance", "missing secondary-to-primary inherited tool mapping")
    if "include_web_search_tool = web_search_global_enabled and query_likely_needs_web_search_tool" in text:
        fail("web_search default exposure", "web_search should be exposed whenever global search is enabled")
    if "force_web_search" not in text or "web_search" not in loop_text:
        fail("regenerate web search", "missing regenerate web-search controls")
    if "stream_model_once(" not in text or "fold_tool_messages_for_final_call(tool_loop_messages)" not in text:
        fail("regenerate tool final", "missing regenerate final folded tool-context call")
    if "tool_messages={len(persisted_tool_messages)}" not in text:
        fail("regenerate transcript persistence", "missing regenerate hidden transcript save marker")
    ok("regenerate streaming gateway")

    if "def build_tool_gateway_debug" not in loop_text or "def log_tool_gateway_debug" not in loop_text:
        fail("tool gateway debug", "missing gateway debug helpers")
    if "[tool_gateway]" not in loop_text:
        fail("tool gateway debug", "missing gateway debug log marker")
    if text.count('"tool_gateway_debug": tool_gateway_debug') < 3:
        fail("tool gateway debug", "chat/edit/regenerate should persist gateway debug meta")
    for marker in ['"route": route', '"forced_tool": forced_tool', '"available_tools": [']:
        if marker not in loop_text:
            fail("tool gateway debug", f"missing debug marker {marker}")
    ok("tool gateway debug")

    if "edit_streaming_search_only" not in text:
        fail("edit streaming tools", "missing edit tool mode")
    if "edit_streaming_tool" not in text:
        fail("edit streaming tools", "missing edit tool execution logs")
    if 'phase="edit_user_message_stream_after_tool"' not in text:
        fail("edit tool final", "missing edit final folded tool-context call")
    if 'f"[edit_user_message_stream] saved assistant conv_id={conv_id} chars={len(assistant_content)} tool_messages={len(persisted_tool_messages)}"' not in text:
        fail("edit transcript persistence", "missing edit hidden transcript save marker")
    if text.count('"tool_status": memory_tool_status') < 3 or text.count('"event_timeline": normalize_event_timeline_for_persist(event_timeline)') < 3:
        fail("edit tool card persistence", "chat, edit, and regenerate should persist tool cards")
    ok("edit streaming gateway")

    if "persisted_tool_messages" not in text:
        fail("tool transcript persistence", "missing persisted tool message collection")
    if '"tool_transcript": True' not in text:
        fail("tool transcript persistence", "missing hidden tool transcript metadata")
    if 'role="tool"' not in text:
        fail("tool transcript persistence", "missing tool role persistence")
    if "append_visible_history_with_tool_context" not in text:
        fail("tool context history", "missing hidden transcript history injection")
    if "<tool_context>" not in text:
        fail("tool context history", "missing folded tool context tag")
    if "folded tool messages for planning call" not in text:
        fail("tool context planning fold", "missing planning-round fold")
    if "format_tool_payload_for_model" not in text:
        fail("tool context formatting", "missing natural-language tool result formatter")
    if "json.dumps(parsed, ensure_ascii=False, indent=2)" in text:
        fail("tool context formatting", "raw JSON pretty-print should not be shown to the model")
    if "[tool result round=" in text:
        fail("tool context formatting", "hidden tool context should not expose raw tool result tags")
    if text.count('"tool_status": memory_tool_status') < 3 or text.count('"event_timeline": normalize_event_timeline_for_persist(event_timeline)') < 3:
        fail("tool card persistence", "chat, edit, and regenerate should persist tool cards")
    if "HISTORY_CONTEXT_CHAR_LIMIT = 120000" not in text:
        fail("tool context budget", "missing total history budget")
    if "HISTORY_CONTEXT_PIN_RECENT_VISIBLE = 6" not in text:
        fail("tool context budget", "missing recent visible pin count")
    if "TOOL_HISTORY_CONTEXT_CHAR_LIMIT = 60000" not in text:
        fail("tool context budget", "missing tool context budget")
    if "[chat_context] history built" not in text:
        fail("tool context budget", "missing context budget log")
    if "skipped_visible" not in text or "skipped_tool_context" not in text:
        fail("tool context budget", "missing skip counters")
    ok("canonical tool transcript context")

    if '"start_date": {"type": ["string", "null"]' not in loop_text or '"end_date": {"type": ["string", "null"]' not in loop_text:
        fail("get_diary date schema", "missing start_date/end_date in tool schema")
    if "date_match = re.search" not in server_text or "month_day_match = re.search" not in server_text:
        fail("get_diary date query parsing", "missing date extraction from query")
    if 'if not normalized_entry_type and start_date and end_date and start_date == end_date:' not in server_text:
        fail("get_diary exact date default", "missing exact-date daily default")
    if 'entry_type == "daily"' not in server_text or "start_date_raw" not in server_text:
        fail("get_diary daily date filter", "missing daily exact-date filter")
    if 'source in {"project_file", "diary"}' not in text:
        fail("full text tool payload", "project file chunks and diary entries must keep full text in stream compaction")
    if '"content": content' not in server_text or "visible_content = content[:safe_max_chars]" in server_text:
        fail("read_project_file full text", "read_project_file must return full original file text")
    ok("get_diary date gateway")

    if "provider_needs_split_thinking_tool_round" not in text:
        fail("thinking tool split helper", "missing provider compatibility helper")
    if '"api.deepseek.com" in normalized_base_url' not in text or '"v4" in normalized_model' not in text:
        fail("thinking tool split helper", "missing official DeepSeek V4 guard")
    if "tool_round_enable_thinking = False" not in text:
        fail("thinking tool split helper", "missing tool-round thinking disable")
    if "suppress_tool_planning_text" not in text:
        fail("thinking tool split helper", "missing silent planning guard")
    ok("thinking tool gateway")

    if "unparsed empty tool_calls fallback" not in text:
        fail("unparsed tool_calls fallback", "missing empty tool_calls save fallback")
    ok("tool_calls fallback")

    print("ALL CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
