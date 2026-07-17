from __future__ import annotations

import logging
import time
import uuid
from pathlib import Path
from urllib.parse import unquote, urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.moment import Moment


MOMENT_UPLOAD_DIR = Path("/root/sora/backend/uploads/moments")
MOMENT_UPLOAD_URL_PREFIX = "/uploads/moments/"
MOMENT_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MOMENT_ORPHAN_GRACE_SECONDS = 24 * 60 * 60

logger = logging.getLogger(__name__)


def moment_image_urls(meta: dict | None) -> set[str]:
    images = (meta or {}).get("images") or []
    if not isinstance(images, list):
        return set()
    return {
        str(item.get("url") or "").strip()
        for item in images
        if isinstance(item, dict) and str(item.get("url") or "").strip()
    }


def moment_image_path(url: str | None) -> Path | None:
    raw = (url or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    path = unquote(parsed.path if parsed.scheme or parsed.netloc else raw)
    if not path.startswith(MOMENT_UPLOAD_URL_PREFIX):
        return None
    filename = Path(path).name
    if not filename or Path(filename).suffix.lower() not in MOMENT_IMAGE_EXTENSIONS:
        return None
    try:
        uuid.UUID(Path(filename).stem)
    except ValueError:
        return None
    root = MOMENT_UPLOAD_DIR.resolve()
    target = (root / filename).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if target.is_symlink():
        return None
    return target


async def referenced_moment_image_paths(db: AsyncSession) -> set[Path]:
    result = await db.execute(select(Moment.meta))
    paths: set[Path] = set()
    for meta in result.scalars().all():
        for url in moment_image_urls(meta):
            path = moment_image_path(url)
            if path is not None:
                paths.add(path)
    return paths


async def cleanup_moment_image_urls(
    db: AsyncSession,
    urls: set[str],
) -> dict[str, int]:
    referenced = await referenced_moment_image_paths(db)
    deleted = 0
    skipped = 0
    errors = 0
    for url in urls:
        path = moment_image_path(url)
        if path is None or path in referenced:
            skipped += 1
            continue
        try:
            if path.is_file():
                path.unlink()
                deleted += 1
            else:
                skipped += 1
        except OSError:
            errors += 1
            logger.exception("Failed to delete unreferenced Moment image: %s", path)
    return {"deleted": deleted, "skipped": skipped, "errors": errors}


async def cleanup_orphan_moment_images(
    db: AsyncSession,
    *,
    dry_run: bool = False,
    grace_seconds: int = MOMENT_ORPHAN_GRACE_SECONDS,
) -> dict[str, object]:
    referenced = await referenced_moment_image_paths(db)
    cutoff = time.time() - max(0, grace_seconds)
    candidates: list[str] = []
    deleted = 0
    errors = 0

    if not MOMENT_UPLOAD_DIR.exists():
        return {
            "dry_run": dry_run,
            "scanned": 0,
            "referenced": len(referenced),
            "candidates": [],
            "deleted": 0,
            "errors": 0,
        }

    scanned = 0
    for path in MOMENT_UPLOAD_DIR.iterdir():
        scanned += 1
        try:
            if path.is_symlink() or not path.is_file():
                continue
            validated = moment_image_path(f"{MOMENT_UPLOAD_URL_PREFIX}{path.name}")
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
            logger.exception("Failed to inspect or delete orphan Moment image: %s", path)

    return {
        "dry_run": dry_run,
        "scanned": scanned,
        "referenced": len(referenced),
        "candidates": sorted(candidates),
        "deleted": deleted,
        "errors": errors,
    }
