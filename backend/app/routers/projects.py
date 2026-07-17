from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from pydantic import BaseModel
from typing import Optional

from app.database import get_db
from app.models.project import Project

router = APIRouter(prefix="/projects", tags=["projects"])


class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    color: Optional[str] = None
    icon: Optional[str] = None
    meta: dict = {}


class ProjectUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    system_prompt: Optional[str] = None
    color: Optional[str] = None
    icon: Optional[str] = None
    meta: Optional[dict] = None


@router.post("/")
async def create_project(body: ProjectCreate, db: AsyncSession = Depends(get_db)):
    project = Project(
        name=body.name,
        description=body.description,
        system_prompt=body.system_prompt,
        color=body.color,
        icon=body.icon,
        meta=body.meta,
    )
    db.add(project)
    await db.commit()
    await db.refresh(project)
    return project


@router.get("/")
async def list_projects(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Project).order_by(Project.updated_at.desc())
    )
    return result.scalars().all()


@router.get("/{project_id}")
async def get_project(project_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.patch("/{project_id}")
async def update_project(project_id: str, body: ProjectUpdate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    for field, value in body.model_dump(exclude_none=True).items():
        if field == "meta" and isinstance(value, dict) and isinstance(project.meta, dict):
            # 浅合并而非整体替换：客户端只发部分 meta 时不会抹掉其它 key
            project.meta = {**project.meta, **value}
        else:
            setattr(project, field, value)

    await db.commit()
    await db.refresh(project)
    return project


@router.delete("/{project_id}")
async def delete_project(project_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    pid = str(project.id)
    deleted = {}

    async def has_column(table_name: str, column_name: str) -> bool:
        result = await db.execute(
            text("""
                SELECT 1
                FROM information_schema.columns
                WHERE table_name = :table_name
                  AND column_name = :column_name
                LIMIT 1
            """),
            {"table_name": table_name, "column_name": column_name},
        )
        return result.scalar_one_or_none() is not None

    async def run_delete(name: str, sql: str):
        result = await db.execute(text(sql), {"pid": pid})
        deleted[name] = result.rowcount or 0

    # Delete conversation children before conversations.
    for table_name in ["messages", "conversation_attachments"]:
        if await has_column(table_name, "conversation_id"):
            await run_delete(
                table_name,
                f"""
                DELETE FROM {table_name}
                WHERE conversation_id IN (
                    SELECT id FROM conversations WHERE project_id = :pid
                )
                """,
            )

    if await has_column("memories", "project_id"):
        await run_delete("memories", "DELETE FROM memories WHERE project_id = :pid")

    if await has_column("project_file_chunks", "project_id"):
        await run_delete("project_file_chunks", "DELETE FROM project_file_chunks WHERE project_id = :pid")
    elif await has_column("project_file_chunks", "file_id"):
        await run_delete(
            "project_file_chunks",
            """
            DELETE FROM project_file_chunks
            WHERE file_id IN (
                SELECT id FROM project_files WHERE project_id = :pid
            )
            """,
        )

    if await has_column("project_files", "project_id"):
        await run_delete("project_files", "DELETE FROM project_files WHERE project_id = :pid")

    if await has_column("conversations", "project_id"):
        await run_delete("conversations", "DELETE FROM conversations WHERE project_id = :pid")

    await db.delete(project)
    await db.commit()

    deleted["projects"] = 1
    return {"ok": True, "deleted": deleted}
