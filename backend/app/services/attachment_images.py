"""会话/草稿图片附件的磁盘存储、压缩与清理。

设计要点（与 moment_images.py 同源，适配附件场景）：
- 原图按 ``<uuid>.<ext>`` 落盘到 ``uploads/attachments/``，文件名即写进
  附件表的 ``image_path`` 列；磁盘原图始终保留原始字节。
- ``image_to_data_url`` 只在"喂给多模态模型"时按需压缩（长边 1568），
  不改动磁盘原图。
- 清理分两层：即时删（删附件/会话时调 ``delete_attachment_image_file``）
  + 定时兜底（``cleanup_orphan_attachment_images`` 扫孤儿）。
"""
from __future__ import annotations

import base64
import io
import logging
import time
import uuid
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation_attachment import ConversationAttachment
from app.models.draft_attachment import DraftAttachment


ATTACHMENT_UPLOAD_DIR = Path("/root/sora/backend/uploads/attachments")
ATTACHMENT_UPLOAD_URL_PREFIX = "/uploads/attachments/"
ATTACHMENT_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
ATTACHMENT_ORPHAN_GRACE_SECONDS = 24 * 60 * 60
# 喂给多模态模型前，把图片长边压到这个上限（磁盘原图不动）
MAX_IMAGE_DIMENSION = 1568

_CONTENT_TYPE_SUFFIX = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

logger = logging.getLogger(__name__)


def _guess_suffix(filename: str | None, content_type: str | None) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in ATTACHMENT_IMAGE_EXTENSIONS:
        return ext
    suffix = _CONTENT_TYPE_SUFFIX.get((content_type or "").lower().strip())
    return suffix or ".png"


def attachment_image_disk_path(stored_name: str | None) -> Path | None:
    """把附件表里存的 ``image_path`` 文件名校验后还原成磁盘路径。

    校验：仅取文件名（防路径注入）、后缀在白名单、主名是合法 uuid、
    解析后仍在上传目录内、不是软链。任一不满足返回 None。
    """
    raw = (stored_name or "").strip()
    if not raw:
        return None
    filename = Path(raw).name
    if not filename or Path(filename).suffix.lower() not in ATTACHMENT_IMAGE_EXTENSIONS:
        return None
    try:
        uuid.UUID(Path(filename).stem)
    except ValueError:
        return None
    root = ATTACHMENT_UPLOAD_DIR.resolve()
    target = (root / filename).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if target.is_symlink():
        return None
    return target


def save_attachment_image(
    data: bytes,
    filename: str | None,
    content_type: str | None = None,
) -> str:
    """把原图字节落盘，返回存储文件名（写进 image_path 列）。"""
    ATTACHMENT_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    suffix = _guess_suffix(filename, content_type)
    stored_name = f"{uuid.uuid4().hex}{suffix}"
    target = ATTACHMENT_UPLOAD_DIR / stored_name
    target.write_bytes(data)
    return stored_name


def image_to_data_url(
    stored_name: str | None,
    max_dim: int = MAX_IMAGE_DIMENSION,
) -> str | None:
    """读盘 + 按需压缩（长边 max_dim）+ 转 data URL，供多模态模型直接看图。

    超过 max_dim 才缩放；带透明通道输出 PNG，否则输出 JPEG（更省体积）。
    任何异常返回 None（调用方据此优雅降级到文字描述）。
    """
    disk = attachment_image_disk_path(stored_name)
    if disk is None or not disk.is_file():
        return None
    try:
        with Image.open(disk) as img:
            img.load()
            width, height = img.size
            scale = min(1.0, float(max_dim) / max(width, height)) if max(width, height) > 0 else 1.0
            if scale < 1.0:
                img = img.resize(
                    (max(1, int(width * scale)), max(1, int(height * scale))),
                    Image.LANCZOS,
                )

            has_alpha = img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info
            )
            buf = io.BytesIO()
            if has_alpha:
                img.convert("RGBA").save(buf, format="PNG", optimize=True)
                mime = "image/png"
            else:
                img.convert("RGB").save(buf, format="JPEG", quality=85)
                mime = "image/jpeg"

            b64 = base64.b64encode(buf.getvalue()).decode("ascii")
            return f"data:{mime};base64,{b64}"
    except Exception:
        logger.exception("Failed to encode attachment image for model: %s", stored_name)
        return None


def delete_attachment_image_file(stored_name: str | None) -> bool:
    """即时删除单张图片文件（删附件/会话时调用）。删成功返回 True。"""
    disk = attachment_image_disk_path(stored_name)
    if disk is None:
        return False
    try:
        if disk.is_file():
            disk.unlink()
            return True
    except OSError:
        logger.exception("Failed to delete attachment image: %s", disk)
    return False


async def referenced_attachment_image_paths(db: AsyncSession) -> set[Path]:
    """扫两张附件表，收集所有仍被引用的图片磁盘路径。"""
    paths: set[Path] = set()
    for model in (ConversationAttachment, DraftAttachment):
        result = await db.execute(
            select(model.image_path).where(model.image_path.isnot(None))
        )
        for name in result.scalars().all():
            path = attachment_image_disk_path(name)
            if path is not None:
                paths.add(path)
    return paths


async def cleanup_orphan_attachment_images(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    grace_seconds: int = ATTACHMENT_ORPHAN_GRACE_SECONDS,
) -> dict[str, object]:
    """定时兜底：删掉"无引用 + 超过宽限期"的孤儿图片文件。"""
    referenced = await referenced_attachment_image_paths(db)
    cutoff = time.time() - max(0, grace_seconds)
    candidates: list[str] = []
    deleted = 0
    errors = 0

    if not ATTACHMENT_UPLOAD_DIR.exists():
        return {
            "dry_run": dry_run,
            "scanned": 0,
            "referenced": len(referenced),
            "candidates": [],
            "deleted": 0,
            "errors": 0,
        }

    scanned = 0
    for path in ATTACHMENT_UPLOAD_DIR.iterdir():
        scanned += 1
        try:
            if path.is_symlink() or not path.is_file():
                continue
            validated = attachment_image_disk_path(path.name)
            if validated is None or validated in referenced:
                continue
            if path.stat().st_mtime >= cutoff:
                continue
            candidates.append(path.name)
            if not dry_run:
                path.unlink()
                deleted += 1
        except OSError:
            errors += 1
            logger.exception("Failed to inspect or delete orphan attachment image: %s", path)

    return {
        "dry_run": dry_run,
        "scanned": scanned,
        "referenced": len(referenced),
        "candidates": sorted(candidates),
        "deleted": deleted,
        "errors": errors,
    }
