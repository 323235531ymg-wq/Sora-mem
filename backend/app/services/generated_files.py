from __future__ import annotations

import logging
import time
from pathlib import Path


GENERATED_FILES_DIR = Path("/root/sora/generated_files")
GENERATED_FILE_RETENTION_DAYS = 7
GENERATED_FILE_CLEANUP_INTERVAL_SECONDS = 3600

_last_cleanup_at = 0.0
logger = logging.getLogger(__name__)


def cleanup_generated_files(*, force: bool = False) -> dict[str, int | bool]:
    global _last_cleanup_at

    now = time.time()
    if not force and now - _last_cleanup_at < GENERATED_FILE_CLEANUP_INTERVAL_SECONDS:
        return {"skipped": True, "deleted": 0, "errors": 0}

    _last_cleanup_at = now
    cutoff = now - GENERATED_FILE_RETENTION_DAYS * 24 * 60 * 60
    deleted = 0
    errors = 0

    if not GENERATED_FILES_DIR.exists():
        return {"skipped": False, "deleted": 0, "errors": 0}

    for path in GENERATED_FILES_DIR.iterdir():
        try:
            if not path.is_file():
                continue
            if path.stat().st_mtime >= cutoff:
                continue
            path.unlink()
            deleted += 1
        except OSError:
            errors += 1
            logger.exception("Failed to cleanup generated file: %s", path)

    return {"skipped": False, "deleted": deleted, "errors": errors}
