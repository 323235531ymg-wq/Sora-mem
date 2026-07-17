import os
from pathlib import Path
from typing import Any
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_setting import AppSetting
from app.routers.project_files import save_project_file_from_text
from app.services.generated_files import cleanup_generated_files


GENERATED_FILES_DIR = Path("/root/sora/generated_files")
ALLOWED_CREATE_FILE_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".json", ".csv", ".py", ".js", ".ts", ".tsx",
    ".jsx", ".html", ".css", ".log", ".yaml", ".yml",
}
MAX_CREATE_FILE_CHARS = 300_000


class ToolUserError(Exception):
    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


async def get_app_setting(db: AsyncSession, key: str, default: str = "") -> str:
    result = await db.execute(select(AppSetting).where(AppSetting.key == key))
    setting = result.scalar_one_or_none()
    return setting.value if setting else default


def safe_generated_filename(filename: str) -> str:
    raw = (filename or "").strip().replace("\\", "/")
    name = raw.split("/")[-1]

    if not name or name in {".", ".."}:
        raise ToolUserError("filename is empty")

    if ".." in name:
        raise ToolUserError("filename cannot contain '..'")

    if not re.match(r"^[A-Za-z0-9._ -]{1,160}$", name):
        raise ToolUserError("filename contains unsupported characters")

    suffix = Path(name).suffix.lower()
    if suffix not in ALLOWED_CREATE_FILE_EXTENSIONS:
        raise ToolUserError(f"Unsupported file extension: {suffix or 'none'}")

    return name


async def create_generated_file(
    db: AsyncSession,
    filename: str,
    content: str,
    overwrite: bool = False,
    save_to_project: bool = False,
    project_id: str | None = None,
    conversation_id: str | None = None,
    is_pinned: bool = False,
) -> dict[str, Any]:
    cleanup_generated_files()

    safe_name = safe_generated_filename(filename)
    text = content or ""

    if not text.strip():
        raise ToolUserError("content is empty")

    if len(text) > MAX_CREATE_FILE_CHARS:
        raise ToolUserError(f"content is too large, max {MAX_CREATE_FILE_CHARS} characters")

    GENERATED_FILES_DIR.mkdir(parents=True, exist_ok=True)
    output_path = (GENERATED_FILES_DIR / safe_name).resolve()
    root_path = GENERATED_FILES_DIR.resolve()

    if root_path not in output_path.parents and output_path != root_path:
        raise ToolUserError("invalid output path")

    if output_path.exists() and not overwrite:
        raise ToolUserError("file already exists", status_code=409)

    previous_content = output_path.read_bytes() if output_path.exists() else None
    output_path.write_text(text, encoding="utf-8")

    project_file_result = None
    try:
        if save_to_project:
            if not project_id:
                raise ToolUserError("project_id is required when save_to_project is true")

            file_type = output_path.suffix.lower().lstrip(".") or None
            project_file_result = await save_project_file_from_text(
                db=db,
                project_id=project_id,
                conversation_id=conversation_id,
                filename=safe_name,
                content_text=text,
                file_type=file_type,
                is_pinned=is_pinned,
            )
    except Exception:
        if previous_content is None:
            output_path.unlink(missing_ok=True)
        else:
            output_path.write_bytes(previous_content)
        raise

    return {
        "ok": True,
        "filename": safe_name,
        "path": str(output_path),
        "download_url": (lambda b: f"{b}/api/tools/download/{safe_name}" if b else f"/api/tools/download/{safe_name}")(os.getenv("PUBLIC_BASE_URL", "").rstrip("/")),
        "size_chars": len(text),
        "overwritten": overwrite,
        "saved_to_project": bool(project_file_result),
        "project_file": project_file_result.get("file") if project_file_result else None,
        "chunk_count": project_file_result.get("chunk_count") if project_file_result else 0,
        "attached_to_conversation": project_file_result.get("attached_to_conversation") if project_file_result else False,
    }
