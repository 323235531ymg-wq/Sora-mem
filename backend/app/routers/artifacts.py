"""Artifact 画布 阶段4a API：会话内 artifact 列表 + 用户手动保存新版本。"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.artifacts import (
    add_artifact_version,
    get_conversation_artifacts_latest,
    ToolUserError,
)
from app.utils.ids import parse_uuid


router = APIRouter(tags=["artifacts"])


class SaveVersionRequest(BaseModel):
    content: str = Field(..., description="新版本的完整内容")


@router.get("/conversations/{conv_id}/artifacts")
async def list_conversation_artifacts(conv_id: str, db: AsyncSession = Depends(get_db)):
    conv_uuid = parse_uuid(conv_id, "conv_id")
    items = await get_conversation_artifacts_latest(db=db, conversation_id=conv_uuid)
    return {"items": items}


@router.post("/artifacts/{artifact_id}/versions")
async def save_artifact_version(
    artifact_id: str,
    body: SaveVersionRequest,
    db: AsyncSession = Depends(get_db),
):
    art_uuid = parse_uuid(artifact_id, "artifact_id")
    try:
        result = await add_artifact_version(
            db=db,
            artifact_id=art_uuid,
            content=body.content,
            created_by="user",
        )
        await db.commit()
        return result
    except ToolUserError as exc:
        await db.rollback()
        raise HTTPException(status_code=exc.status_code or 400, detail=exc.detail)


@router.post("/artifacts/{artifact_id}/sync-to-project")
async def sync_artifact_to_project(artifact_id: str, db: AsyncSession = Depends(get_db)):
    from sqlalchemy import select
    from app.models import Artifact, ArtifactVersion
    from app.models.conversation import Conversation
    from app.routers.project_files import save_project_file_from_text
    from app.services.artifacts import ARTIFACT_FILES_DIR

    art_uuid = parse_uuid(artifact_id, "artifact_id")
    art = await db.get(Artifact, art_uuid)
    if art is None:
        raise HTTPException(status_code=404, detail="artifact not found")

    conv = await db.get(Conversation, art.conversation_id)
    if conv is None or conv.project_id is None:
        raise HTTPException(status_code=400, detail="conversation is not in a project")

    ver_q = await db.execute(
        select(ArtifactVersion)
        .where(ArtifactVersion.artifact_id == art.id, ArtifactVersion.version == art.current_version)
        .limit(1)
    )
    ver = ver_q.scalar_one_or_none()
    if ver is None:
        raise HTTPException(status_code=404, detail="current version file not found")

    file_path = ARTIFACT_FILES_DIR / ver.filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="stored file missing on disk")
    content_text = file_path.read_text(encoding="utf-8")

    display_filename = f"{art.base_name}.{art.extension}" if art.extension else art.base_name
    proj_result = await save_project_file_from_text(
        db=db,
        project_id=str(conv.project_id),
        filename=display_filename,
        content_text=content_text,
        file_type=(art.extension or None),
        conversation_id=str(art.conversation_id),
        is_pinned=False,
    )
    await db.commit()
    return {
        "ok": True,
        "artifact_id": str(art.id),
        "project_id": str(conv.project_id),
        "version": art.current_version,
        "project_file": proj_result.get("file") if isinstance(proj_result, dict) else None,
    }
