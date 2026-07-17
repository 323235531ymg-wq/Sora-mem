from fastapi import APIRouter, Depends, HTTPException, UploadFile, File as FastAPIFile
from pydantic import BaseModel, Field
from sqlalchemy import select, desc, func
import json
import re
from sqlalchemy.dialects.postgresql import insert
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlparse
import uuid
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.proactive import get_latest_daily_conversation
from app.utils.moment_generation import create_generated_moment
from app.models.conversation import Conversation, Message
from app.ws import broadcast_event
from app.utils.embedding import get_embedding_and_model, get_embedding_config
from app.utils.memory_errors import read_recent_memory_errors
from app.models.app_setting import AppSetting
from app.models.project import Project
from app.models.memory import Memory
from app.models.diary import Diary
from app.models.moment import Moment, MomentComment
from app.models.project_file import ProjectFile, ProjectFileChunk, ConversationFileLink
from app.models.conversation_attachment import ConversationAttachment

router = APIRouter(prefix="/admin", tags=["admin"])

LARGE_INLINE_SETTING_KEYS = {"appearance_bg_image", "appearance_bg_image_mobile", "appearance_bg_image_desktop"}
MAX_INLINE_SETTING_BYTES = 300_000
BACKGROUND_UPLOAD_DIR = Path("/root/sora/backend/uploads/backgrounds")
BACKGROUND_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_BACKGROUND_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
BACKGROUND_UPLOAD_URL_PREFIX = "/uploads/backgrounds/"


ALWAYS_HIDDEN_SETTING_KEYS = {"vapid_private_key"}


def sanitize_setting_value_for_response(key: str, value: str) -> str:
    if key in LARGE_INLINE_SETTING_KEYS and len(value or "") > MAX_INLINE_SETTING_BYTES:
        return ""
    # /admin/settings 是全量读取口：密钥类键必须与 /admin/api-config 同等打码，
    # 否则 api-config 的掩码会被这个端点整个绕过（前端只从这里读开关/主题类键，不受影响）。
    if key in ALWAYS_HIDDEN_SETTING_KEYS:
        return ""
    if key.endswith("_api_key"):
        return mask_api_key(value or "")
    if key == "model_presets":
        return mask_model_presets(value or "")
    return value or ""


SETTING_KEY_PATTERN = re.compile(r"^[a-z0-9_]{1,64}$")
MAX_SETTING_VALUE_BYTES = 100_000


def validate_setting_value_for_write(key: str, value: str) -> None:
    if not SETTING_KEY_PATTERN.fullmatch(key or ""):
        raise HTTPException(status_code=400, detail="Invalid setting key")
    if key in LARGE_INLINE_SETTING_KEYS:
        if (value or "").startswith("data:") and len(value or "") > MAX_INLINE_SETTING_BYTES:
            raise HTTPException(
                status_code=413,
                detail="Background image is too large to store inline. Use a smaller image or file URL.",
            )
        return
    if len((value or "").encode("utf-8")) > MAX_SETTING_VALUE_BYTES:
        raise HTTPException(status_code=413, detail="Setting value is too large")


def background_upload_path_from_setting(value: str | None) -> Path | None:
    raw = (value or "").strip()
    if not raw:
        return None

    parsed = urlparse(raw)
    path = unquote(parsed.path if parsed.scheme or parsed.netloc else raw)
    path = path.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith(BACKGROUND_UPLOAD_URL_PREFIX):
        return None

    filename = Path(path).name
    if not filename:
        return None

    target = (BACKGROUND_UPLOAD_DIR / filename).resolve()
    upload_root = BACKGROUND_UPLOAD_DIR.resolve()
    try:
        target.relative_to(upload_root)
    except ValueError:
        return None

    return target


async def cleanup_replaced_background_file(db: AsyncSession, old_value: str | None, new_value: str | None) -> bool:
    old_path = background_upload_path_from_setting(old_value)
    if not old_path:
        return False

    new_path = background_upload_path_from_setting(new_value)
    if new_path and old_path == new_path:
        return False

    result = await db.execute(select(AppSetting.value).where(AppSetting.key.in_(LARGE_INLINE_SETTING_KEYS)))
    still_referenced_paths = {
        path
        for path in (background_upload_path_from_setting(value) for value in result.scalars().all())
        if path is not None
    }
    if old_path in still_referenced_paths:
        return False

    try:
        if old_path.is_file():
            old_path.unlink()
            return True
    except OSError:
        return False

    return False



class RebuildEmbeddingsRequest(BaseModel):
    target: str = "all"
    only_missing: bool = True
    limit: int = Field(default=50, ge=1, le=500)


@router.post("/rebuild-embeddings")
async def rebuild_embeddings(body: RebuildEmbeddingsRequest, db: AsyncSession = Depends(get_db)):
    allowed_targets = {"all", "memories", "diary", "project_file_chunks"}
    if body.target not in allowed_targets:
        raise HTTPException(status_code=400, detail="Invalid target")

    stats = {
        "memories": {"scanned": 0, "updated": 0, "failed": 0},
        "diary": {"scanned": 0, "updated": 0, "failed": 0},
        "project_file_chunks": {"scanned": 0, "updated": 0, "failed": 0},
    }

    async def rebuild_for_model(name: str, model, text_getter):
        stmt = select(model).limit(body.limit)
        if body.only_missing:
            stmt = stmt.where(model.embedding == None)

        result = await db.execute(stmt)
        rows = result.scalars().all()

        for row in rows:
            stats[name]["scanned"] += 1
            text = (text_getter(row) or "").strip()
            if not text:
                stats[name]["failed"] += 1
                continue

            embedding, embedding_model = await get_embedding_and_model(text[:8000])
            if embedding:
                row.embedding = embedding
                if hasattr(row, "embedding_model"):
                    row.embedding_model = embedding_model
                stats[name]["updated"] += 1
            else:
                stats[name]["failed"] += 1

    if body.target in {"all", "memories"}:
        await rebuild_for_model("memories", Memory, lambda row: row.content)

    if body.target in {"all", "diary"}:
        await rebuild_for_model("diary", Diary, lambda row: row.content)

    if body.target in {"all", "project_file_chunks"}:
        await rebuild_for_model("project_file_chunks", ProjectFileChunk, lambda row: row.content)

    await db.commit()

    return {
        "ok": True,
        "target": body.target,
        "only_missing": body.only_missing,
        "limit": body.limit,
        "stats": stats,
    }


@router.get("/memory-health")
async def memory_health(db: AsyncSession = Depends(get_db)):
    """记忆子系统健康状况：缺向量数、待迁移向量数、近 24 小时错误。"""
    from sqlalchemy import func, or_

    config = await get_embedding_config()
    current_model = config["model"]
    embedding_configured = bool(config["api_key"] and config["model"] and config["base_url"])

    total = int((await db.execute(select(func.count(Memory.id)))).scalar() or 0)
    archived = int((await db.execute(
        select(func.count(Memory.id)).where(Memory.archived == True)
    )).scalar() or 0)
    missing_embedding = int((await db.execute(
        select(func.count(Memory.id)).where(Memory.embedding == None)
    )).scalar() or 0)
    pending_reembedding = int((await db.execute(
        select(func.count(Memory.id)).where(
            Memory.embedding != None,
            or_(Memory.embedding_model == None, Memory.embedding_model != current_model),
        )
    )).scalar() or 0)

    recent_errors = read_recent_memory_errors(hours=24)
    error_counts: dict[str, int] = {}
    for event in recent_errors:
        kind = str(event.get("kind") or "unknown")
        error_counts[kind] = error_counts.get(kind, 0) + 1

    return {
        "ok": True,
        "embedding_configured": embedding_configured,
        "embedding_model": current_model,
        "memories": {
            "total": total,
            "archived": archived,
            "missing_embedding": missing_embedding,
            "pending_reembedding": pending_reembedding,
        },
        "errors_24h": {
            "total": len(recent_errors),
            "by_kind": error_counts,
            "recent": recent_errors[-20:],
        },
    }


@router.get("/status")
async def admin_status(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppSetting))
    rows = result.scalars().all()
    settings_map = {row.key: row.value for row in rows}

    def has_value(key: str) -> bool:
        return bool((settings_map.get(key) or "").strip())

    def setting_value(key: str) -> str:
        return (settings_map.get(key) or "").strip()

    proactive_result = await db.execute(
        select(Moment)
        .where(Moment.source_type == "proactive")
        .order_by(desc(Moment.created_at))
        .limit(1)
    )
    latest_proactive = proactive_result.scalar_one_or_none()

    backup_dir = Path("/root/sora/backups")
    backups = sorted(
        backup_dir.glob("sora-export-*.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ) if backup_dir.exists() else []

    latest_backup = None
    if backups:
        item = backups[0]
        stat = item.stat()
        latest_backup = {
            "path": str(item),
            "size_bytes": stat.st_size,
            "modified_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
        }

    return {
        "ok": True,
        "service": "sora-backend",
        "version": "2.0.0",
        "now": datetime.now(timezone.utc).isoformat(),
        "websocket": {
            "events_path": "/ws/events",
        },
        "model_config": {
            "chat_provider": setting_value("chat_provider"),
            "chat_model": setting_value("chat_model"),
            "chat_base_url": setting_value("chat_base_url"),
            "chat_api_key_configured": has_value("chat_api_key"),
            "title_model": setting_value("title_model"),
            "title_base_url": setting_value("title_base_url"),
            "title_api_key_configured": has_value("title_api_key"),
            "memory_model": setting_value("memory_model"),
            "memory_base_url": setting_value("memory_base_url"),
            "memory_api_key_configured": has_value("memory_api_key"),
            "embedding_model": setting_value("embedding_model"),
            "embedding_base_url": setting_value("embedding_base_url"),
            "embedding_api_key_configured": has_value("embedding_api_key"),
            "tavily_api_key_configured": has_value("tavily_api_key"),
            "vision_model": settings_map.get("vision_model", ""),
            "vision_base_url": settings_map.get("vision_base_url", ""),
            "vision_api_key_configured": has_value("vision_api_key"),
        },
        "proactive": {
            "enabled": settings_map.get("proactive_enabled", "true"),
            "idle_minutes": settings_map.get("proactive_idle_minutes", "90"),
            "cooldown_minutes": settings_map.get("proactive_cooldown_minutes", "90"),
            "sleep_enabled": settings_map.get("proactive_sleep_enabled", "true"),
            "sleep_start": settings_map.get("proactive_sleep_start", "00:30"),
            "sleep_end": settings_map.get("proactive_sleep_end", "08:30"),
            "sleep_timezone": settings_map.get("proactive_sleep_timezone", "Asia/Shanghai"),
            "latest_moment_at": latest_proactive.created_at.isoformat() if latest_proactive else None,
            "latest_moment_id": str(latest_proactive.id) if latest_proactive else None,
            "latest_moment_type": latest_proactive.source_type if latest_proactive else None,
        },
        "backup": {
            "directory": str(backup_dir),
            "count": len(backups),
            "latest": latest_backup,
        },
    }


@router.post("/proactive/send_test")
async def send_test_proactive_message(db: AsyncSession = Depends(get_db)):
    moment, draft = await create_generated_moment(
        db,
        scope="daily",
        visibility="private",
        meta_extra={
            "trigger": "admin_test",
            "legacy_chat_dual_write": False,
        },
    )
    await db.commit()
    await db.refresh(moment)

    await broadcast_event({
        "type": "proactive_moment_test",
        "moment_id": str(moment.id),
        "content": moment.content,
        "scope": moment.scope,
        "sources_used": moment.sources_used or [],
        "created_at": moment.created_at.isoformat() if moment.created_at else None,
    })

    return {
        "ok": True,
        "type": "proactive_moment_test",
        "bypasses_sleep": True,
        "moment_id": str(moment.id),
        "content": moment.content,
        "sources_used": draft.get("sources_used", []),
    }


@router.post("/debug/ws/test_broadcast")
async def test_ws_broadcast():
    await broadcast_event({
        "type": "ws_test",
        "message": "hello from Sora backend",
    })
    return {"ok": True}



class AppSettingUpdate(BaseModel):
    value: str


@router.get("/settings")
async def list_settings(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppSetting))
    settings = result.scalars().all()
    return {item.key: sanitize_setting_value_for_response(item.key, item.value) for item in settings}


@router.post("/background-image")
async def upload_background_image(file: UploadFile = FastAPIFile(...)):
    content_type = (file.content_type or "").lower()
    if content_type not in ALLOWED_BACKGROUND_TYPES:
        raise HTTPException(status_code=400, detail="Only JPG, PNG, WebP, or GIF images are supported")

    max_bytes = 8 * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if not data:
        raise HTTPException(status_code=400, detail="Empty image file")
    if len(data) > max_bytes:
        raise HTTPException(status_code=413, detail="Background image is too large")

    suffix = ALLOWED_BACKGROUND_TYPES[content_type]
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    target = BACKGROUND_UPLOAD_DIR / stored_name
    target.write_bytes(data)

    return {"url": f"/uploads/backgrounds/{stored_name}"}


@router.patch("/settings/{key}")
async def update_setting(key: str, body: AppSettingUpdate, db: AsyncSession = Depends(get_db)):
    validate_setting_value_for_write(key, body.value)
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    old_value = setting.value if setting else ""

    # 防呆：GET 打码后若有调用方把掩码值原样写回，保留库内真值，避免毁掉密钥
    if (key.endswith("_api_key") or key == "model_presets") and API_KEY_MASK_MARKER in (body.value or ""):
        return {"ok": True, "key": key, "value": sanitize_setting_value_for_response(key, old_value)}

    if setting:
        setting.value = body.value
    else:
        setting = AppSetting(key=key, value=body.value)
        db.add(setting)

    await db.commit()
    if key in LARGE_INLINE_SETTING_KEYS:
        await cleanup_replaced_background_file(db, old_value, body.value)

    return {"ok": True, "key": key, "value": body.value}




def dt(value):
    return value.isoformat() if value else None


def parse_dt(value):
    return datetime.fromisoformat(value) if value else None


def parse_uuid(value):
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail=f"Invalid id in import data: {value!r}")


class ImportRequest(BaseModel):
    data: dict
    overwrite: bool = True
    import_settings: bool = True


def without_none(row: dict) -> dict:
    return {key: value for key, value in row.items() if value is not None}


async def upsert_row(db: AsyncSession, model, values: dict, overwrite: bool = True):
    if "id" not in values and "key" not in values:
        raise HTTPException(status_code=400, detail=f"Missing primary key for {model.__tablename__}")

    pk = "id" if "id" in values else "key"
    stmt = insert(model).values(**values)

    if overwrite:
        update_values = {
            key: getattr(stmt.excluded, key)
            for key in values.keys()
            if key != pk
        }
        stmt = stmt.on_conflict_do_update(
            index_elements=[getattr(model, pk)],
            set_=update_values,
        )
    else:
        stmt = stmt.on_conflict_do_nothing(index_elements=[getattr(model, pk)])

    await db.execute(stmt)


def _strip_preset_api_keys(raw: str) -> str:
    """把 model_presets JSON 里每个预设内嵌的 api_key 置空（导出脱敏用）。"""
    try:
        presets = json.loads(raw or "[]")
    except Exception:
        return "[]"
    if isinstance(presets, list):
        for preset in presets:
            if isinstance(preset, dict) and "api_key" in preset:
                preset["api_key"] = ""
    return json.dumps(presets, ensure_ascii=False)


def export_safe_app_settings(settings) -> dict:
    """导出 app_settings 时抹掉敏感密钥：所有 *_api_key 键置空、model_presets 内嵌 key 置空。
    保留键名方便迁移后手动补填；配合导入端点对空值跳过，不会覆盖目标环境已有密钥。"""
    result = {}
    for item in settings:
        if item.key.endswith("_api_key"):
            result[item.key] = ""
        elif item.key == "model_presets":
            result[item.key] = _strip_preset_api_keys(item.value)
        else:
            result[item.key] = item.value
    return result


@router.get("/export")
async def export_all_data(db: AsyncSession = Depends(get_db)):
    projects = (await db.execute(select(Project))).scalars().all()
    conversations = (await db.execute(select(Conversation))).scalars().all()
    messages = (await db.execute(select(Message))).scalars().all()
    memories = (await db.execute(select(Memory))).scalars().all()
    diaries = (await db.execute(select(Diary))).scalars().all()
    project_files = (await db.execute(select(ProjectFile))).scalars().all()
    project_file_chunks = (await db.execute(select(ProjectFileChunk))).scalars().all()
    file_links = (await db.execute(select(ConversationFileLink))).scalars().all()
    attachments = (await db.execute(select(ConversationAttachment))).scalars().all()
    moments = (await db.execute(select(Moment))).scalars().all()
    moment_comments = (await db.execute(select(MomentComment))).scalars().all()
    settings = (await db.execute(select(AppSetting))).scalars().all()

    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "version": "sora-backend-export-v1",
        "projects": [
            {
                "id": str(p.id),
                "name": p.name,
                "description": p.description,
                "system_prompt": p.system_prompt,
                "color": p.color,
                "icon": p.icon,
                "meta": p.meta or {},
                "created_at": dt(p.created_at),
                "updated_at": dt(p.updated_at),
            }
            for p in projects
        ],
        "conversations": [
            {
                "id": str(c.id),
                "title": c.title,
                "summary": c.summary,
                "carryover_context": c.carryover_context,
                "project_id": str(c.project_id) if c.project_id else None,
                "pinned": bool(c.pinned),
                "archived": bool(c.archived),
                "created_at": dt(c.created_at),
                "updated_at": dt(c.updated_at),
            }
            for c in conversations
        ],
        "messages": [
            {
                "id": str(m.id),
                "conversation_id": str(m.conversation_id),
                "role": m.role,
                "content": m.content,
                "token_count": m.token_count,
                "meta": m.meta or {},
                "created_at": dt(m.created_at),
            }
            for m in messages
        ],
        "memories": [
            {
                "id": str(mem.id),
                "content": mem.content,
                "summary": mem.summary,
                "heat": mem.heat,
                "mood_score": mem.mood_score,
                "locked": mem.locked,
                "category": mem.category,
                "tags": mem.tags or [],
                "project_id": str(mem.project_id) if mem.project_id else None,
                "source_conversation_id": str(mem.source_conversation_id) if mem.source_conversation_id else None,
                "created_at": dt(mem.created_at),
                "updated_at": dt(mem.updated_at),
            }
            for mem in memories
        ],
        "diary": [
            {
                "id": str(d.id),
                "entry_type": d.entry_type,
                "title": d.title,
                "content": d.content,
                "mood": d.mood,
                "mood_score": d.mood_score,
                "locked": d.locked,
                "tags": d.tags or [],
                "period_start": dt(d.period_start),
                "period_end": dt(d.period_end),
                "date": dt(d.date),
                "created_at": dt(d.created_at),
                "updated_at": dt(d.updated_at),
            }
            for d in diaries
        ],
        "project_files": [
            {
                "id": str(f.id),
                "project_id": str(f.project_id),
                "conversation_id": str(f.conversation_id) if f.conversation_id else None,
                "filename": f.filename,
                "file_type": f.file_type,
                "content_text": f.content_text,
                "summary": f.summary,
                "is_pinned": f.is_pinned,
                "created_at": dt(f.created_at),
                "updated_at": dt(f.updated_at),
            }
            for f in project_files
        ],
        "project_file_chunks": [
            {
                "id": str(chunk.id),
                "file_id": str(chunk.file_id),
                "chunk_index": chunk.chunk_index,
                "content": chunk.content,
                "created_at": dt(chunk.created_at),
            }
            for chunk in project_file_chunks
        ],
        "conversation_file_links": [
            {
                "id": str(link.id),
                "conversation_id": str(link.conversation_id),
                "file_id": str(link.file_id),
                "is_active": link.is_active,
                "created_at": dt(link.created_at),
            }
            for link in file_links
        ],
        "conversation_attachments": [
            {
                "id": str(att.id),
                "conversation_id": str(att.conversation_id),
                "filename": att.filename,
                "file_type": att.file_type,
                "content_text": att.content_text,
                "created_at": dt(att.created_at),
            }
            for att in attachments
        ],
        "moments": [
            {
                "id": str(mo.id),
                "content": mo.content,
                "mood": mo.mood,
                "mood_score": mo.mood_score,
                "source_type": mo.source_type,
                "source_id": mo.source_id,
                "visibility": mo.visibility,
                "scope": mo.scope,
                "project_id": str(mo.project_id) if mo.project_id else None,
                "meta": mo.meta or {},
                "sources_used": mo.sources_used or [],
                "archived": bool(mo.archived),
                "archived_at": dt(mo.archived_at),
                "archive_reason": mo.archive_reason,
                "locked": bool(mo.locked),
                "locked_at": dt(mo.locked_at),
                "assistant_liked_at": dt(mo.assistant_liked_at),
                "user_liked_at": dt(mo.user_liked_at),
                "created_at": dt(mo.created_at),
                "updated_at": dt(mo.updated_at),
            }
            for mo in moments
        ],
        "moment_comments": [
            {
                "id": str(mc.id),
                "moment_id": str(mc.moment_id),
                "role": mc.role,
                "author": mc.author,
                "content": mc.content,
                "meta": mc.meta or {},
                "created_at": dt(mc.created_at),
            }
            for mc in moment_comments
        ],
        "app_settings": export_safe_app_settings(settings),
    }


API_CONFIG_KEYS = {
    "chat_provider",
    "chat_model",
    "memory_model",
    "memory_api_key",
    "memory_base_url",
    "chat_api_key",
    "chat_base_url",
    "model_presets",
    "active_chat_preset_id",
    "title_model",
    "title_api_key",
    "title_base_url",
    "embedding_model",
    "embedding_api_key",
    "embedding_base_url",
    "tavily_api_key",
    "vision_model",
    "vision_api_key",
    "vision_base_url",
    "compression_enabled",
    "compression_threshold",
}


class ApiConfigUpdate(BaseModel):
    values: dict[str, str]


SECRET_API_CONFIG_KEYS = {key for key in API_CONFIG_KEYS if key.endswith("_api_key")}
API_KEY_MASK_MARKER = "******"


def mask_api_key(value: str) -> str:
    """Replace the middle of a key with ******; real keys never contain that marker."""
    value = value or ""
    if not value:
        return ""
    if len(value) >= 12:
        return f"{value[:4]}{API_KEY_MASK_MARKER}{value[-4:]}"
    return API_KEY_MASK_MARKER


def is_masked_api_key(value: str | None) -> bool:
    return bool(value) and API_KEY_MASK_MARKER in value


def mask_model_presets(raw: str) -> str:
    """model_presets is a JSON array of presets, each may carry its own api_key."""
    if not raw:
        return raw
    try:
        presets = json.loads(raw)
        if not isinstance(presets, list):
            return raw
        for preset in presets:
            if isinstance(preset, dict) and preset.get("api_key"):
                preset["api_key"] = mask_api_key(str(preset["api_key"]))
        return json.dumps(presets, ensure_ascii=False)
    except (ValueError, TypeError):
        return raw


def stored_preset_keys(raw: str) -> dict[str, str]:
    try:
        presets = json.loads(raw or "[]")
        if not isinstance(presets, list):
            return {}
        return {
            str(p.get("id")): str(p.get("api_key") or "")
            for p in presets
            if isinstance(p, dict) and p.get("id")
        }
    except (ValueError, TypeError):
        return {}


def unmask_model_presets(raw: str, stored_keys: dict[str, str]) -> str:
    """Restore real keys for presets the frontend sent back still masked."""
    try:
        presets = json.loads(raw)
        if not isinstance(presets, list):
            return raw
        for preset in presets:
            if isinstance(preset, dict) and is_masked_api_key(preset.get("api_key")):
                preset["api_key"] = stored_keys.get(str(preset.get("id")), "")
        return json.dumps(presets, ensure_ascii=False)
    except (ValueError, TypeError):
        return raw


@router.get("/api-config")
async def get_api_config(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(AppSetting).where(AppSetting.key.in_(API_CONFIG_KEYS)))
    rows = result.scalars().all()
    stored = {row.key: row.value for row in rows}

    response = {}
    for key in sorted(API_CONFIG_KEYS):
        value = stored.get(key, "")
        if key in SECRET_API_CONFIG_KEYS:
            value = mask_api_key(value)
        elif key == "model_presets":
            value = mask_model_presets(value)
        response[key] = value
    return response


@router.patch("/api-config")
async def update_api_config(body: ApiConfigUpdate, db: AsyncSession = Depends(get_db)):
    saved = {}

    stored_result = await db.execute(select(AppSetting).where(AppSetting.key.in_(API_CONFIG_KEYS)))
    stored = {row.key: row.value for row in stored_result.scalars().all()}
    preset_keys = stored_preset_keys(stored.get("model_presets", ""))

    # 切换预设时前端会把 active preset 的 key 拷给 chat/title key；
    # 如果拷过来的还是掩码，要从存量预设里找回真实 key
    incoming_active_preset = body.values.get("active_chat_preset_id")

    for key, value in body.values.items():
        if key not in API_CONFIG_KEYS:
            continue

        if key == "model_presets":
            value = unmask_model_presets(value, preset_keys)
        elif key in SECRET_API_CONFIG_KEYS and is_masked_api_key(value):
            if key in ("chat_api_key", "title_api_key") and incoming_active_preset:
                resolved = preset_keys.get(str(incoming_active_preset), "")
                if resolved:
                    value = resolved
                else:
                    continue  # 找不到真实 key，保留库里现有值
            else:
                continue  # 掩码原样发回 = 用户没改这个 key，保留现有值

        result = await db.execute(select(AppSetting).where(AppSetting.key == key))
        setting = result.scalar_one_or_none()

        if setting:
            setting.value = value
        else:
            setting = AppSetting(key=key, value=value)
            db.add(setting)

        saved[key] = mask_api_key(value) if key in SECRET_API_CONFIG_KEYS else (
            mask_model_presets(value) if key == "model_presets" else value
        )

    await db.commit()

    return {
        "ok": True,
        "saved": saved,
    }


@router.get("/thinking-rules")
async def get_thinking_rules(db: AsyncSession = Depends(get_db)):
    from app.utils.llm import get_thinking_rules as _get_rules, DEFAULT_THINKING_RULES
    rules = await _get_rules(db)
    return {"rules": rules, "is_default": rules is DEFAULT_THINKING_RULES or rules == DEFAULT_THINKING_RULES}


@router.put("/thinking-rules")
async def update_thinking_rules(body: dict, db: AsyncSession = Depends(get_db)):
    rules = body.get("rules")
    if not isinstance(rules, list):
        raise HTTPException(status_code=400, detail="rules must be a JSON array")
    for i, rule in enumerate(rules):
        if not isinstance(rule, dict):
            raise HTTPException(status_code=400, detail=f"Rule {i} must be an object")
        if not rule.get("name"):
            raise HTTPException(status_code=400, detail=f"Rule {i} missing name")

    value = json.dumps(rules, ensure_ascii=False)
    result = await db.execute(select(AppSetting).where(AppSetting.key == "thinking_rules"))
    setting = result.scalar_one_or_none()
    if setting:
        setting.value = value
    else:
        db.add(AppSetting(key="thinking_rules", value=value))
    await db.commit()
    return {"ok": True, "rules": rules}


@router.get("/data-summary")
async def get_data_summary(db: AsyncSession = Depends(get_db)):
    """Lightweight counts for the settings page; replaces pulling the full export."""
    conversations = (await db.execute(select(func.count(Conversation.id)))).scalar() or 0
    messages = (await db.execute(select(func.count(Message.id)))).scalar() or 0
    memories = (await db.execute(select(func.count(Memory.id)))).scalar() or 0

    presets_result = await db.execute(select(AppSetting).where(AppSetting.key == "model_presets"))
    presets_row = presets_result.scalar_one_or_none()
    model_configs = 0
    if presets_row and presets_row.value:
        try:
            parsed = json.loads(presets_row.value)
            if isinstance(parsed, list):
                model_configs = len(parsed)
        except (ValueError, TypeError):
            model_configs = 0

    return {
        "conversations": int(conversations),
        "messages": int(messages),
        "memories": int(memories),
        "model_configs": model_configs,
    }


@router.post("/import")
async def import_all_data(body: ImportRequest, db: AsyncSession = Depends(get_db)):
    data = body.data

    if data.get("version") != "sora-backend-export-v1":
        raise HTTPException(status_code=400, detail="Unsupported import version")

    stats = {
        "projects": 0,
        "conversations": 0,
        "messages": 0,
        "memories": 0,
        "diary": 0,
        "project_files": 0,
        "project_file_chunks": 0,
        "conversation_file_links": 0,
        "conversation_attachments": 0,
        "moments": 0,
        "moment_comments": 0,
        "app_settings": 0,
    }

    for p in data.get("projects", []):
        await upsert_row(db, Project, without_none({
            "id": parse_uuid(p.get("id")),
            "name": p.get("name"),
            "description": p.get("description"),
            "system_prompt": p.get("system_prompt"),
            "color": p.get("color"),
            "icon": p.get("icon"),
            "meta": p.get("meta") or {},
            "created_at": parse_dt(p.get("created_at")),
            "updated_at": parse_dt(p.get("updated_at")),
        }), body.overwrite)
        stats["projects"] += 1

    for c in data.get("conversations", []):
        await upsert_row(db, Conversation, without_none({
            "id": parse_uuid(c.get("id")),
            "title": c.get("title"),
            "summary": c.get("summary"),
            "carryover_context": c.get("carryover_context"),
            "pinned": c.get("pinned", False),
            "archived": c.get("archived", False),
            "project_id": parse_uuid(c.get("project_id")),
            "created_at": parse_dt(c.get("created_at")),
            "updated_at": parse_dt(c.get("updated_at")),
        }), body.overwrite)
        stats["conversations"] += 1

    for m in data.get("messages", []):
        await upsert_row(db, Message, without_none({
            "id": parse_uuid(m.get("id")),
            "conversation_id": parse_uuid(m.get("conversation_id")),
            "role": m.get("role"),
            "content": m.get("content"),
            "token_count": m.get("token_count"),
            "meta": m.get("meta") or {},
            "created_at": parse_dt(m.get("created_at")),
        }), body.overwrite)
        stats["messages"] += 1

    for mem in data.get("memories", []):
        await upsert_row(db, Memory, without_none({
            "id": parse_uuid(mem.get("id")),
            "content": mem.get("content"),
            "summary": mem.get("summary"),
            "heat": mem.get("heat", 1.0),
            "mood_score": mem.get("mood_score", 0.5),
            "locked": mem.get("locked", False),
            "category": mem.get("category"),
            "tags": mem.get("tags") or [],
            "project_id": parse_uuid(mem.get("project_id")),
            "source_conversation_id": parse_uuid(mem.get("source_conversation_id")),
            "created_at": parse_dt(mem.get("created_at")),
            "updated_at": parse_dt(mem.get("updated_at")),
        }), body.overwrite)
        stats["memories"] += 1

    for d in data.get("diary", []):
        await upsert_row(db, Diary, without_none({
            "id": parse_uuid(d.get("id")),
            "entry_type": d.get("entry_type", "daily"),
            "title": d.get("title"),
            "content": d.get("content"),
            "mood": d.get("mood"),
            "mood_score": d.get("mood_score"),
            "locked": d.get("locked", False),
            "tags": d.get("tags") or [],
            "period_start": parse_dt(d.get("period_start")),
            "period_end": parse_dt(d.get("period_end")),
            "date": parse_dt(d.get("date")),
            "created_at": parse_dt(d.get("created_at")),
            "updated_at": parse_dt(d.get("updated_at")),
        }), body.overwrite)
        stats["diary"] += 1

    for f in data.get("project_files", []):
        await upsert_row(db, ProjectFile, without_none({
            "id": parse_uuid(f.get("id")),
            "project_id": parse_uuid(f.get("project_id")),
            "conversation_id": parse_uuid(f.get("conversation_id")),
            "filename": f.get("filename"),
            "file_type": f.get("file_type"),
            "content_text": f.get("content_text"),
            "summary": f.get("summary"),
            "is_pinned": f.get("is_pinned", False),
            "created_at": parse_dt(f.get("created_at")),
            "updated_at": parse_dt(f.get("updated_at")),
        }), body.overwrite)
        stats["project_files"] += 1

    for chunk in data.get("project_file_chunks", []):
        await upsert_row(db, ProjectFileChunk, without_none({
            "id": parse_uuid(chunk.get("id")),
            "file_id": parse_uuid(chunk.get("file_id")),
            "chunk_index": chunk.get("chunk_index"),
            "content": chunk.get("content"),
            "created_at": parse_dt(chunk.get("created_at")),
        }), body.overwrite)
        stats["project_file_chunks"] += 1

    for link in data.get("conversation_file_links", []):
        await upsert_row(db, ConversationFileLink, without_none({
            "id": parse_uuid(link.get("id")),
            "conversation_id": parse_uuid(link.get("conversation_id")),
            "file_id": parse_uuid(link.get("file_id")),
            "is_active": link.get("is_active", True),
            "created_at": parse_dt(link.get("created_at")),
        }), body.overwrite)
        stats["conversation_file_links"] += 1

    for att in data.get("conversation_attachments", []):
        await upsert_row(db, ConversationAttachment, without_none({
            "id": parse_uuid(att.get("id")),
            "conversation_id": parse_uuid(att.get("conversation_id")),
            "filename": att.get("filename"),
            "file_type": att.get("file_type"),
            "content_text": att.get("content_text"),
            "created_at": parse_dt(att.get("created_at")),
        }), body.overwrite)
        stats["conversation_attachments"] += 1

    for mo in data.get("moments", []):
        await upsert_row(db, Moment, without_none({
            "id": parse_uuid(mo.get("id")),
            "content": mo.get("content"),
            "mood": mo.get("mood"),
            "mood_score": mo.get("mood_score"),
            "source_type": mo.get("source_type"),
            "source_id": mo.get("source_id"),
            "visibility": mo.get("visibility"),
            "scope": mo.get("scope"),
            "project_id": parse_uuid(mo.get("project_id")),
            "meta": mo.get("meta") or {},
            "sources_used": mo.get("sources_used") or [],
            "archived": mo.get("archived", False),
            "archived_at": parse_dt(mo.get("archived_at")),
            "archive_reason": mo.get("archive_reason"),
            "locked": mo.get("locked", False),
            "locked_at": parse_dt(mo.get("locked_at")),
            "assistant_liked_at": parse_dt(mo.get("assistant_liked_at")),
            "user_liked_at": parse_dt(mo.get("user_liked_at")),
            "created_at": parse_dt(mo.get("created_at")),
            "updated_at": parse_dt(mo.get("updated_at")),
        }), body.overwrite)
        stats["moments"] += 1

    for mc in data.get("moment_comments", []):
        await upsert_row(db, MomentComment, without_none({
            "id": parse_uuid(mc.get("id")),
            "moment_id": parse_uuid(mc.get("moment_id")),
            "role": mc.get("role"),
            "author": mc.get("author"),
            "content": mc.get("content"),
            "meta": mc.get("meta") or {},
            "created_at": parse_dt(mc.get("created_at")),
        }), body.overwrite)
        stats["moment_comments"] += 1

    if body.import_settings:
        for key, value in (data.get("app_settings") or {}).items():
            if value is None or value == "":
                continue
            await upsert_row(db, AppSetting, {
                "key": key,
                "value": value,
            }, body.overwrite)
            stats["app_settings"] += 1

    await db.commit()

    return {
        "ok": True,
        "overwrite": body.overwrite,
        "import_settings": body.import_settings,
        "stats": stats,
        "note": "Embeddings are not restored by this import endpoint.",
    }
