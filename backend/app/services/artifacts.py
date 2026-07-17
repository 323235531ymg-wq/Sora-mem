"""Artifact 画布 阶段4a 后端服务：新建/升版本 artifact，落盘+入库。

- 落盘文件名格式：{base_name}__{artifact_short}__v{n}.{ext}
- download_url 指向落盘的文件名；前端下载时用 base_name.ext 作为用户可见名
- 一次操作 = 落盘 + INSERT ArtifactVersion（+ 首版还要 INSERT Artifact）
"""
import os
import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artifact, ArtifactVersion
from app.services.external_tools import (
    MAX_CREATE_FILE_CHARS,
    ToolUserError,
    safe_generated_filename,
)

# 2026-07-17 P0 修复：artifact 版本文件从 generated_files 挪到独立目录。
# generated_files 有"7 天 mtime 全删"的定时清理（cleanup_generated_files），
# artifact 内容只存磁盘不存库，放在那里会被清理器吃掉（已丢过 10 个版本）。
# 此目录不参与任何 mtime 清理，只被孤儿扫描（对照 artifact_versions 表）管理。
ARTIFACT_FILES_DIR = Path("/root/sora/artifact_files")


_TEXT_LIKE_EXTS = {"md", "markdown", "txt", "html", "htm", "css", "json", "yaml", "yml", "xml"}


def split_base_and_ext(filename: str) -> tuple[str, str]:
    """把 filename 拆成 (base_name, extension)。无后缀时 extension=''。"""
    if not filename:
        return ("untitled", "")
    stem = Path(filename).stem or "untitled"
    ext = Path(filename).suffix.lstrip(".").lower()
    return (stem, ext)


def compute_word_count(text: str) -> int:
    """中英混算：汉字每字 1，英数按连续段 1。"""
    if not text:
        return 0
    han = len(re.findall(r"[一-鿿]", text))
    words = len(re.findall(r"[A-Za-z0-9]+", text))
    return han + words


def compute_line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + 1


def _make_stored_filename(base_name: str, artifact_id: uuid.UUID, version: int, ext: str) -> str:
    # 阶段4b-fix (2026-07-05)：stored filename 必须 pass safe_generated_filename 的 ASCII 白名单
    # base_name 里的中文/emoji/等非 ASCII 全替换成下划线；若替换后全空则用 artifact
    safe_base = re.sub(r"[^A-Za-z0-9_\-]", "_", base_name)[:80].strip("_") or "artifact"
    short = artifact_id.hex[:8]
    if ext:
        return f"{safe_base}__{short}__v{version}.{ext}"
    return f"{safe_base}__{short}__v{version}"


def _write_to_generated_files(stored_filename: str, content: str) -> Path:
    safe_name = safe_generated_filename(stored_filename)
    ARTIFACT_FILES_DIR.mkdir(parents=True, exist_ok=True)
    output_path = (ARTIFACT_FILES_DIR / safe_name).resolve()
    root_path = ARTIFACT_FILES_DIR.resolve()
    if root_path not in output_path.parents and output_path != root_path:
        raise ToolUserError("invalid output path")
    output_path.write_text(content, encoding="utf-8")
    return output_path


def _download_url(stored_filename: str) -> str:
    base = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
    return f"{base}/api/tools/download/{stored_filename}" if base else f"/api/tools/download/{stored_filename}"


def artifact_version_to_dict(art: Artifact, ver: ArtifactVersion) -> dict[str, Any]:
    display_filename = f"{art.base_name}.{art.extension}" if art.extension else art.base_name
    return {
        "artifact_id": str(art.id),
        "conversation_id": str(art.conversation_id),
        "filename": display_filename,
        "base_name": art.base_name,
        "extension": art.extension,
        "version": ver.version,
        "current_version": art.current_version,
        "stored_filename": ver.filename,
        "download_url": _download_url(ver.filename),
        "word_count": ver.word_count,
        "line_count": ver.line_count,
        "size_bytes": ver.size_bytes,
        "created_by": ver.created_by,
        "created_at": ver.created_at.isoformat() if ver.created_at else None,
        "updated_at": art.updated_at.isoformat() if art.updated_at else None,
    }


async def register_artifact_first_version(
    db: AsyncSession,
    *,
    conversation_id: uuid.UUID,
    filename: str,
    content: str,
    created_by: str = "ai",
) -> dict[str, Any]:
    text = content or ""
    if not text.strip():
        raise ToolUserError("content is empty")
    if len(text) > MAX_CREATE_FILE_CHARS:
        raise ToolUserError(f"content is too large, max {MAX_CREATE_FILE_CHARS} characters")

    base_name, ext = split_base_and_ext(filename)
    artifact_id = uuid.uuid4()
    stored = _make_stored_filename(base_name, artifact_id, 1, ext)

    output_path = _write_to_generated_files(stored, text)

    try:
        art = Artifact(
            id=artifact_id,
            conversation_id=conversation_id,
            base_name=base_name,
            extension=ext,
            current_version=1,
        )
        db.add(art)
        await db.flush()

        ver = ArtifactVersion(
            artifact_id=artifact_id,
            version=1,
            filename=stored,
            word_count=compute_word_count(text),
            line_count=compute_line_count(text),
            size_bytes=len(text.encode("utf-8")),
            created_by=created_by,
        )
        db.add(ver)
        await db.flush()
        await db.refresh(art)
        await db.refresh(ver)
    except Exception:
        # 入库失败时把刚写的盘上文件收回去，不留孤儿（兜底还有每日孤儿扫描）
        output_path.unlink(missing_ok=True)
        raise
    return artifact_version_to_dict(art, ver)


async def add_artifact_version(
    db: AsyncSession,
    *,
    artifact_id: uuid.UUID,
    content: str,
    created_by: str = "user",
) -> dict[str, Any]:
    text = content or ""
    if not text.strip():
        raise ToolUserError("content is empty")
    if len(text) > MAX_CREATE_FILE_CHARS:
        raise ToolUserError(f"content is too large, max {MAX_CREATE_FILE_CHARS} characters")

    art = await db.get(Artifact, artifact_id)
    if art is None:
        raise ToolUserError("artifact not found", status_code=404)

    next_version = int(art.current_version or 1) + 1
    stored = _make_stored_filename(art.base_name, art.id, next_version, art.extension)

    output_path = _write_to_generated_files(stored, text)

    try:
        ver = ArtifactVersion(
            artifact_id=art.id,
            version=next_version,
            filename=stored,
            word_count=compute_word_count(text),
            line_count=compute_line_count(text),
            size_bytes=len(text.encode("utf-8")),
            created_by=created_by,
        )
        db.add(ver)
        art.current_version = next_version
        await db.flush()
        await db.refresh(art)
        await db.refresh(ver)
    except Exception:
        # 入库失败时把刚写的盘上文件收回去，不留孤儿（兜底还有每日孤儿扫描）
        output_path.unlink(missing_ok=True)
        raise
    return artifact_version_to_dict(art, ver)


async def get_conversation_artifacts_latest(
    db: AsyncSession,
    *,
    conversation_id: uuid.UUID,
) -> list[dict[str, Any]]:
    """列出会话下所有 artifact，各自返回最新版本 metadata。"""
    q = await db.execute(
        select(Artifact).where(Artifact.conversation_id == conversation_id).order_by(Artifact.updated_at.desc())
    )
    arts = q.scalars().all()
    result: list[dict[str, Any]] = []
    for art in arts:
        vq = await db.execute(
            select(ArtifactVersion)
            .where(ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version)
            .limit(1)
        )
        ver = vq.scalar_one_or_none()
        if ver is None:
            continue
        result.append(artifact_version_to_dict(art, ver))
    return result


async def get_artifact_by_id(
    db: AsyncSession,
    *,
    artifact_id: uuid.UUID,
) -> dict[str, Any] | None:
    art = await db.get(Artifact, artifact_id)
    if art is None:
        return None
    vq = await db.execute(
        select(ArtifactVersion)
        .where(ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version)
        .limit(1)
    )
    ver = vq.scalar_one_or_none()
    if ver is None:
        return None
    return artifact_version_to_dict(art, ver)


_CODE_LIKE_EXTS_FOR_NOTE = {"py","js","ts","jsx","tsx","rb","go","rs","java","c","cpp","cc","h","hpp","cs","kt","swift","php","sh","bash","zsh","sql","lua","r","scala","dart"}


async def build_artifacts_context_note(
    db: AsyncSession,
    recent_msgs,
    *,
    limit: int = 10,
    snippet_chars: int = 5000,
) -> str:
    """给 AI 注入的可见 artifact 摘要（带内容截断）。
    与工具调用结果/附件一致，跟消息压缩绑定：只有当消息里 event_timeline 提到过某 artifact
    且该消息未被 compression covered、未被 hidden，才会注入。
    """
    compression_covered_ids = set()
    for _m in recent_msgs or []:
        _meta = _m.meta if isinstance(getattr(_m, "meta", None), dict) else {}
        if getattr(_m, "role", None) == "summary" and _meta.get("kind") == "compression":
            for _cid in (_meta.get("covered_ids") or []):
                compression_covered_ids.add(str(_cid))

    seen_ids: list[str] = []
    seen_set: set[str] = set()
    for _m in recent_msgs or []:
        if str(getattr(_m, "id", "")) in compression_covered_ids:
            continue
        _meta = _m.meta if isinstance(getattr(_m, "meta", None), dict) else {}
        if _meta.get("hidden"):
            continue
        if getattr(_m, "role", None) == "summary":
            continue
        _et = _meta.get("event_timeline")
        if not isinstance(_et, list):
            continue
        for _n in _et:
            if not isinstance(_n, dict):
                continue
            if _n.get("tool") == "create_file" and _n.get("status") == "done":
                _aid = _n.get("artifact_id")
                if _aid and str(_aid) not in seen_set:
                    seen_set.add(str(_aid))
                    seen_ids.append(str(_aid))

    if not seen_ids:
        return ""

    art_uuids = []
    for s in seen_ids:
        try:
            art_uuids.append(uuid.UUID(s))
        except Exception:
            pass
    if not art_uuids:
        return ""

    q = await db.execute(
        select(Artifact).where(Artifact.id.in_(art_uuids)).order_by(Artifact.updated_at.desc())
    )
    arts = q.scalars().all()
    items: list[dict[str, Any]] = []
    for art in arts:
        vq = await db.execute(
            select(ArtifactVersion)
            .where(ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version)
            .limit(1)
        )
        ver = vq.scalar_one_or_none()
        if ver is None:
            continue
        items.append(artifact_version_to_dict(art, ver))
    if not items:
        return ""
    top = items[:limit]
    remainder = len(items) - len(top)
    lines = [
        "[Current artifacts in this conversation]",
        "The following files exist as artifact cards in this chat. Their full (or truncated) content is included below so you can revise them accurately.",
        "- To MODIFY one of these files: call `create_file` with the correct `artifact_id`, and put the FULL new content in `content` (not a diff).",
        "- To CREATE a new file: call `create_file` without `artifact_id`.",
        "- When the user asks to modify a file that appears in this list, ALWAYS use `create_file` with `artifact_id`. Do NOT search project files or call `read_project_file` — those tools do not contain artifact content.",
        "",
    ]
    from pathlib import Path as _Path
    for it in top:
        ext = (it.get("extension") or "").lower()
        if ext in _CODE_LIKE_EXTS_FOR_NOTE:
            metric = f"{it.get('line_count', 0)} lines"
        else:
            metric = f"{it.get('word_count', 0)} words"
        header = f"### {it.get('filename')}\nartifact_id: {it.get('artifact_id')}\nversion: v{it.get('version')}  |  {metric}"
        # 读文件内容截断
        stored = it.get("stored_filename") or ""
        content_text = ""
        try:
            fp = ARTIFACT_FILES_DIR / stored
            if stored and fp.exists():
                raw = fp.read_text(encoding="utf-8", errors="replace")
                if len(raw) > snippet_chars:
                    content_text = raw[:snippet_chars] + f"\n...(truncated, {len(raw) - snippet_chars} more chars)"
                else:
                    content_text = raw
        except Exception:
            content_text = "(unable to read file content)"
        fence = "```"
        lines.append(header)
        lines.append(f"{fence}{ext}")
        lines.append(content_text)
        lines.append(fence)
        lines.append("")
    if remainder > 0:
        lines.append(f"(+ {remainder} older artifacts not shown)")
    return "\n".join(lines)
