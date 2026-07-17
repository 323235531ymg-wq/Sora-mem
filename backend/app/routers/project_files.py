from fastapi import APIRouter, Depends, HTTPException, UploadFile, File as FastAPIFile, Form
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from pydantic import BaseModel
from typing import Optional
import uuid
from app.utils.ids import parse_uuid
import httpx
import io
import re
from pypdf import PdfReader
from docx import Document

from app.database import get_db
from app.models.project_file import ProjectFile, ProjectFileChunk, ConversationFileLink
from app.models.conversation import Message
from app.utils.embedding import get_embedding, get_embedding_and_model
from app.services.memory_gateway import escape_like
from app.config import settings
from app.utils.llm import chat_completion
from app.utils.turns import count_completed_turns

router = APIRouter(prefix="/project-files", tags=["project-files"])

PROJECT_FILE_CHUNK_SIZE = 1200
PROJECT_FILE_CHUNK_OVERLAP = 150
PROJECT_FILE_DISTANCE_THRESHOLD = 0.5


def chunk_text(
    text_content: str,
    chunk_size: int = PROJECT_FILE_CHUNK_SIZE,
    overlap: int = PROJECT_FILE_CHUNK_OVERLAP,
) -> list[str]:
    text_content = re.sub(r"\n\s*\n+", "\n\n", (text_content or "").strip())
    if not text_content:
        return []

    chunks = []
    start = 0
    length = len(text_content)

    while start < length:
        end = min(start + chunk_size, length)
        chunk = text_content[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = max(end - overlap, start + 1)

    return chunks


def serialize_project_file(file: ProjectFile) -> dict:
    return {
        "id": str(file.id) if file.id else None,
        "project_id": str(file.project_id) if file.project_id else None,
        "conversation_id": str(file.conversation_id) if file.conversation_id else None,
        "filename": file.filename,
        "file_type": file.file_type,
        "summary": file.summary,
        "is_pinned": file.is_pinned,
        "content_length": len(file.content_text or ""),
        "created_at": file.created_at.isoformat() if file.created_at else None,
        "updated_at": file.updated_at.isoformat() if file.updated_at else None,
    }


async def summarize_file_content(db: AsyncSession, content_text: str) -> str:
    trimmed = content_text[:6000]

    prompt = f"""请为下面这份项目文件生成一段简洁摘要，方便后续对话作为背景资料使用。
要求：
1. 用中文
2. 80到180字
3. 重点说明主题、用途、关键信息
4. 不要分点

文件内容：
{trimmed}
"""

    try:
        summary = await chat_completion(
            db,
            [{"role": "user", "content": prompt}],
            max_tokens=220,
        )
        return summary.strip() or trimmed[:300]
    except Exception as e:
        print(f"Project file summarize error: {e}")
        return trimmed[:300]


class ProjectFileUploadTextRequest(BaseModel):
    project_id: str
    filename: str
    content_text: str
    file_type: Optional[str] = None
    conversation_id: Optional[str] = None
    is_pinned: bool = False


class ProjectFileUpdateRequest(BaseModel):
    filename: Optional[str] = None
    summary: Optional[str] = None
    is_pinned: Optional[bool] = None


def extract_text_from_upload(filename: str, data: bytes) -> tuple[str, str]:
    name = filename or "uploaded_file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""

    if ext in {"txt", "md", "markdown", "py", "js", "ts", "tsx", "jsx", "json", "csv", "log"}:
        try:
            return data.decode("utf-8"), ext
        except UnicodeDecodeError:
            return data.decode("utf-8", errors="ignore"), ext

    if ext == "pdf":
        reader = PdfReader(io.BytesIO(data))
        pages = []
        for page in reader.pages[:80]:
            pages.append(page.extract_text() or "")
        text = "\n".join(pages).strip()
        return text or "[PDF 无可提取文字]", "pdf"

    if ext == "docx":
        doc = Document(io.BytesIO(data))
        text = "\n".join([p.text for p in doc.paragraphs]).strip()
        return text or "[DOCX 无可提取文字]", "docx"

    raise HTTPException(status_code=400, detail=f"Unsupported file type: {ext or 'unknown'}")


async def save_project_file_from_text(
    db: AsyncSession,
    project_id: str,
    filename: str,
    content_text: str,
    file_type: Optional[str] = None,
    conversation_id: Optional[str] = None,
    is_pinned: bool = False,
):
    if not content_text.strip():
        raise HTTPException(status_code=400, detail="file text is empty")

    project_uuid = parse_uuid(project_id, "project id")
    conversation_uuid = parse_uuid(conversation_id, "conversation id") if conversation_id else None

    summary = await summarize_file_content(db, content_text)

    project_file = ProjectFile(
        project_id=project_uuid,
        conversation_id=conversation_uuid,
        filename=filename,
        file_type=file_type,
        content_text=content_text,
        summary=summary,
        is_pinned=is_pinned,
    )
    db.add(project_file)
    await db.flush()

    chunks = chunk_text(content_text)
    for index, chunk in enumerate(chunks):
        embedding, emb_model = await get_embedding_and_model(chunk)
        if embedding is None:
            raise HTTPException(status_code=502, detail=f"Embedding failed for chunk {index}; file was not saved")
        db.add(
            ProjectFileChunk(
                file_id=project_file.id,
                chunk_index=index,
                content=chunk,
                embedding=embedding,
                embedding_model=emb_model,
            )
        )

    if conversation_uuid:
        messages_result = await db.execute(
            select(Message).where(Message.conversation_id == conversation_uuid)
        )
        activated_at_turn = count_completed_turns(messages_result.scalars().all())

        db.add(
            ConversationFileLink(
                conversation_id=conversation_uuid,
                file_id=project_file.id,
                is_active=True,
                activated_at_turn=activated_at_turn,
            )
        )

    await db.commit()
    await db.refresh(project_file)

    return {
        "ok": True,
        "file": serialize_project_file(project_file),
        "chunk_count": len(chunks),
        "attached_to_conversation": bool(conversation_uuid),
    }


@router.post("/upload")
async def upload_project_file_binary(
    project_id: str = Form(...),
    conversation_id: Optional[str] = Form(None),
    is_pinned: bool = Form(False),
    file: UploadFile = FastAPIFile(...),
    db: AsyncSession = Depends(get_db),
):
    max_bytes = 10 * 1024 * 1024
    data = await file.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise HTTPException(status_code=400, detail="file is too large, max 10MB")

    content_text, file_type = extract_text_from_upload(file.filename or "uploaded_file", data)

    return await save_project_file_from_text(
        db=db,
        project_id=project_id,
        conversation_id=conversation_id,
        filename=file.filename or "uploaded_file",
        content_text=content_text,
        file_type=file_type,
        is_pinned=is_pinned,
    )


@router.post("/upload_text")
async def upload_project_file(body: ProjectFileUploadTextRequest, db: AsyncSession = Depends(get_db)):
    return await save_project_file_from_text(
        db=db,
        project_id=body.project_id,
        conversation_id=body.conversation_id,
        filename=body.filename,
        content_text=body.content_text,
        file_type=body.file_type,
        is_pinned=body.is_pinned,
    )


@router.get("/")
async def list_project_files(
    project_id: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(ProjectFile).order_by(ProjectFile.created_at.desc())
    if project_id:
        stmt = stmt.where(ProjectFile.project_id == parse_uuid(project_id, "project id"))

    result = await db.execute(stmt)
    files = result.scalars().all()
    return [serialize_project_file(file) for file in files]


@router.get("/{file_id}")
async def get_project_file(file_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(ProjectFile).where(ProjectFile.id == parse_uuid(file_id, "file id")))
    file = result.scalar_one_or_none()
    if not file:
        raise HTTPException(status_code=404, detail="Project file not found")

    data = serialize_project_file(file)
    data["content_text"] = file.content_text
    return data


@router.patch("/{file_id}")
async def update_project_file(
    file_id: str,
    body: ProjectFileUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(ProjectFile).where(ProjectFile.id == parse_uuid(file_id, "file id")))
    file = result.scalar_one_or_none()
    if not file:
        raise HTTPException(status_code=404, detail="Project file not found")

    for field, value in body.model_dump(exclude_none=True).items():
        setattr(file, field, value)

    await db.commit()
    await db.refresh(file)
    return serialize_project_file(file)


@router.delete("/{file_id}")
async def delete_project_file(file_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(ProjectFile).where(ProjectFile.id == parse_uuid(file_id, "file id")))
    file = result.scalar_one_or_none()
    if not file:
        raise HTTPException(status_code=404, detail="Project file not found")

    await db.delete(file)
    await db.commit()
    return {"ok": True}


@router.get("/search/")
async def search_project_files(
    q: str,
    project_id: Optional[str] = None,
    limit: int = 5,
    db: AsyncSession = Depends(get_db),
):
    cleaned = (q or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Query must not be empty")

    safe_limit = max(1, min(limit, 10))
    candidate_limit = max(safe_limit * 4, 16)

    tokens = [
        t.strip() for t in cleaned.replace("\u3002", " ").replace("\uff0c", " ")
        .replace("\u3001", " ").replace("\uff1a", " ").replace(":", " ").split()
        if len(t.strip()) >= 2
    ]

    where_project = ""
    base_params: dict = {"candidate_limit": candidate_limit}
    if project_id:
        pid = str(parse_uuid(project_id, "project id"))
        where_project = "AND pf.project_id = :pid"
        base_params["pid"] = pid

    candidates: dict[str, dict] = {}

    embedding, emb_model = await get_embedding_and_model(cleaned)
    if embedding is not None:
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        vec_params = dict(base_params)
        vec_params["vec"] = vec_str
        vec_params["distance_threshold"] = PROJECT_FILE_DISTANCE_THRESHOLD
        vec_params["embedding_model"] = emb_model
        vec_sql = text(f"""
            SELECT pfc.id, pfc.file_id, pfc.chunk_index, pfc.content,
                   pf.filename, pf.summary, pf.project_id,
                   pfc.embedding <=> CAST(:vec AS vector) AS distance
            FROM project_file_chunks pfc
            JOIN project_files pf ON pf.id = pfc.file_id
            WHERE pfc.embedding IS NOT NULL
              AND pfc.embedding_model = :embedding_model
              {where_project}
              AND (pfc.embedding <=> CAST(:vec AS vector)) < :distance_threshold
            ORDER BY pfc.embedding <=> CAST(:vec AS vector)
            LIMIT :candidate_limit
        """)
        result = await db.execute(vec_sql, vec_params)
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            dist = float(m["distance"])
            candidates[rid] = {
                "chunk_id": rid, "file_id": str(m["file_id"]),
                "chunk_index": m["chunk_index"], "content": m["content"],
                "filename": m["filename"], "summary": m["summary"],
                "project_id": str(m["project_id"]) if m["project_id"] else None,
                "vector_score": max(0.0, min(1.0 - dist, 1.0)),
                "keyword_score": 0.0,
            }

    if tokens:
        kw_clauses = []
        kw_params = dict(base_params)
        for i, token in enumerate(tokens[:8]):
            key = f"kw{i}"
            kw_params[key] = f"%{escape_like(token)}%"
            kw_clauses.append(f"(pf.filename ILIKE :{key} OR pf.summary ILIKE :{key} OR pfc.content ILIKE :{key})")
        kw_sql = text(f"""
            SELECT pfc.id, pfc.file_id, pfc.chunk_index, pfc.content,
                   pf.filename, pf.summary, pf.project_id
            FROM project_file_chunks pfc
            JOIN project_files pf ON pf.id = pfc.file_id
            WHERE ({" OR ".join(kw_clauses)})
              {where_project}
            ORDER BY pf.updated_at DESC, pfc.chunk_index ASC
            LIMIT :candidate_limit
        """)
        result = await db.execute(kw_sql, kw_params)
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            hits = sum(
                1 for token in tokens[:8]
                for field in [m["filename"] or "", m["summary"] or "", m["content"] or ""]
                if token.lower() in field.lower()
            )
            ks = min(hits / max(len(tokens[:8]), 1), 1.0)
            if rid in candidates:
                candidates[rid]["keyword_score"] = ks
            else:
                candidates[rid] = {
                    "chunk_id": rid, "file_id": str(m["file_id"]),
                    "chunk_index": m["chunk_index"], "content": m["content"],
                    "filename": m["filename"], "summary": m["summary"],
                    "project_id": str(m["project_id"]) if m["project_id"] else None,
                    "vector_score": 0.0,
                    "keyword_score": ks,
                }

    if not candidates:
        return []

    for c in candidates.values():
        vs = c["vector_score"]
        ks = c["keyword_score"]
        bonus = 0.06 if vs > 0 and ks > 0 else 0.0
        c["relevance"] = max(vs, ks * 0.92) + bonus

    ranked = sorted(candidates.values(), key=lambda x: x["relevance"], reverse=True)[:safe_limit]
    for c in ranked:
        c.pop("vector_score", None)
        c.pop("keyword_score", None)
        c.pop("relevance", None)
    return ranked
