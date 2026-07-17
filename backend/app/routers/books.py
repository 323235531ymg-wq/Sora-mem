"""Reader REST API: books shelf, chapter reading, upload, progress, categories."""
import asyncio
import json
import os
import tempfile
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File as FastAPIFile, Form
from pydantic import BaseModel, Field
from sqlalchemy import select, func, delete, and_
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.app_setting import AppSetting
from app.models.book import Book, BookChapter, Annotation
from app.services.book_import import import_book
from app.services.book_preread import preread_current_and_next
from app.utils.ids import parse_uuid

router = APIRouter(prefix="/books", tags=["books"])

RESERVED_CATEGORIES_KEY = "reader_categories"  # app_settings key holding empty-category placeholders

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB


def serialize_book(book: Book, annotation_count: int = 0, latest_ai_note: str | None = None) -> dict:
    meta = book.meta or {}
    return {
        "book_id": str(book.id),
        "title": book.title,
        "author": book.author,
        "format": book.format,
        "tags": book.tags or [],
        "pinned": bool(meta.get("pinned")),
        "total_chapters": book.total_chapters,
        "current_chapter": book.current_chapter,
        "max_progress": float(book.max_progress or 0.0),
        "last_offset": int(meta.get("last_offset") or 0),
        "footnotes": meta.get("footnotes") or {},
        "annotation_count": annotation_count,
        "latest_ai_note": latest_ai_note,
        "created_at": book.created_at.isoformat() if book.created_at else None,
        "updated_at": book.updated_at.isoformat() if book.updated_at else None,
    }


async def _load_reserved_categories(db: AsyncSession) -> list[str]:
    row = (await db.execute(
        select(AppSetting).where(AppSetting.key == RESERVED_CATEGORIES_KEY)
    )).scalar_one_or_none()
    if not row or not row.value:
        return []
    try:
        data = json.loads(row.value)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [str(x).strip() for x in data if str(x).strip()]


async def _save_reserved_categories(db: AsyncSession, names: list[str]) -> None:
    payload = json.dumps(list(dict.fromkeys(n.strip() for n in names if n.strip())), ensure_ascii=False)
    row = (await db.execute(
        select(AppSetting).where(AppSetting.key == RESERVED_CATEGORIES_KEY)
    )).scalar_one_or_none()
    if row:
        row.value = payload
    else:
        db.add(AppSetting(key=RESERVED_CATEGORIES_KEY, value=payload))


async def _annotation_counts(db: AsyncSession, book_ids: list) -> dict:
    if not book_ids:
        return {}
    res = await db.execute(
        select(Annotation.book_id, func.count(Annotation.id))
        .where(Annotation.book_id.in_(book_ids))
        .group_by(Annotation.book_id)
    )
    return {row[0]: int(row[1]) for row in res.all()}


async def _latest_ai_notes(db: AsyncSession, book_ids: list) -> dict:
    """Return {book_id: note} for the most recent AI-authored annotation of each book."""
    if not book_ids:
        return {}
    # find (book_id, max created_at) per book among source=ai
    subq = (
        select(Annotation.book_id, func.max(Annotation.created_at).label("max_at"))
        .where(Annotation.book_id.in_(book_ids), Annotation.source == "ai")
        .group_by(Annotation.book_id)
        .subquery()
    )
    res = await db.execute(
        select(Annotation.book_id, Annotation.note)
        .join(subq, and_(
            Annotation.book_id == subq.c.book_id,
            Annotation.created_at == subq.c.max_at,
        ))
        .where(Annotation.source == "ai")
    )
    return {row[0]: (row[1] or None) for row in res.all()}


class BookUpdate(BaseModel):
    title: Optional[str] = None
    author: Optional[str] = None
    tags: Optional[list[str]] = None
    pinned: Optional[bool] = None
    current_chapter: Optional[int] = Field(default=None, ge=0)
    last_offset: Optional[int] = Field(default=None, ge=0)
    max_progress: Optional[float] = Field(default=None, ge=0, le=1)


class CategoryCreate(BaseModel):
    name: str


class CategoryRename(BaseModel):
    new_name: str


@router.get("")
async def list_books(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(Book).order_by(Book.updated_at.desc()))).scalars().all()
    ids = [b.id for b in rows]
    counts = await _annotation_counts(db, ids)
    notes = await _latest_ai_notes(db, ids)
    return {"ok": True, "count": len(rows), "items": [serialize_book(b, counts.get(b.id, 0), notes.get(b.id)) for b in rows]}


@router.get("/{book_id}")
async def get_book(book_id: str, db: AsyncSession = Depends(get_db)):
    bid = parse_uuid(book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    chapters = (await db.execute(
        select(BookChapter).where(BookChapter.book_id == bid).order_by(BookChapter.chapter_index.asc())
    )).scalars().all()
    counts = await _annotation_counts(db, [bid])
    notes = await _latest_ai_notes(db, [bid])
    return {
        "ok": True,
        "book": serialize_book(book, counts.get(bid, 0), notes.get(bid)),
        "chapters": [
            {"index": c.chapter_index, "title": c.title, "char_count": c.char_count}
            for c in chapters
        ],
    }


@router.get("/{book_id}/chapters/{index}")
async def get_chapter(book_id: str, index: int, db: AsyncSession = Depends(get_db)):
    bid = parse_uuid(book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    chapter = (await db.execute(
        select(BookChapter).where(BookChapter.book_id == bid, BookChapter.chapter_index == index)
    )).scalar_one_or_none()
    if not chapter:
        raise HTTPException(status_code=404, detail="chapter not found")
    return {
        "ok": True,
        "book_id": book_id,
        "book_title": book.title,
        "index": chapter.chapter_index,
        "title": chapter.title,
        "content": chapter.content,
        "char_count": chapter.char_count,
        "total_chapters": book.total_chapters,
        "has_prev": index > 0,
        "has_next": index < (book.total_chapters or 0) - 1,
    }


@router.patch("/{book_id}")
async def update_book(book_id: str, body: BookUpdate, db: AsyncSession = Depends(get_db)):
    bid = parse_uuid(book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    provided = getattr(body, "model_fields_set", getattr(body, "__fields_set__", set()))
    if "title" in provided and body.title is not None:
        book.title = body.title.strip() or book.title
    if "author" in provided:
        book.author = (body.author or "").strip() or None
    if "tags" in provided and body.tags is not None:
        book.tags = [t.strip() for t in body.tags if t and t.strip()]
    if "pinned" in provided and body.pinned is not None:
        book.meta = {**(book.meta or {}), "pinned": bool(body.pinned)}
    if "current_chapter" in provided and body.current_chapter is not None:
        book.current_chapter = max(0, min(body.current_chapter, (book.total_chapters or 1) - 1))
    if "last_offset" in provided and body.last_offset is not None:
        book.meta = {**(book.meta or {}), "last_offset": max(0, int(body.last_offset))}
    if "max_progress" in provided and body.max_progress is not None:
        new_progress = min(1.0, max(0.0, float(body.max_progress)))
        book.max_progress = max(float(book.max_progress or 0.0), new_progress)
    await db.commit()
    await db.refresh(book)
    counts = await _annotation_counts(db, [bid])
    notes = await _latest_ai_notes(db, [bid])
    return {"ok": True, "book": serialize_book(book, counts.get(bid, 0), notes.get(bid))}


@router.post("/upload")
async def upload_book(
    file: UploadFile = FastAPIFile(...),
    title: Optional[str] = Form(None),
    author: Optional[str] = Form(None),
    tags: Optional[str] = Form(None),
    db: AsyncSession = Depends(get_db),
):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".txt", ".epub"):
        raise HTTPException(status_code=400, detail="only .txt / .epub supported")

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large (max 20 MB)")

    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tmp:
            tmp.write(data)
            tmp_path = tmp.name
        # import_book opens its own session; keep filename for a nicer default title
        result = await import_book(
            tmp_path,
            title=(title or "").strip() or os.path.splitext(file.filename or "")[0],
            author=(author or "").strip() or None,
            tags=tag_list,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)
    return {"ok": True, **result}


@router.delete("/{book_id}")
async def delete_book(book_id: str, db: AsyncSession = Depends(get_db)):
    bid = parse_uuid(book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    await db.execute(delete(Book).where(Book.id == bid))  # FK cascade removes chapters + annotations
    await db.commit()
    return {"ok": True, "deleted": book_id}


@router.get("/categories/all")
async def list_categories(db: AsyncSession = Depends(get_db)):
    """Union of (categories every book was tagged with) ∪ (reserved empty categories).
    Each entry has a count of how many books currently carry that tag."""
    books = (await db.execute(select(Book))).scalars().all()
    counts: dict[str, int] = {}
    for b in books:
        for tag in (b.tags or []):
            t = str(tag).strip()
            if t:
                counts[t] = counts.get(t, 0) + 1
    reserved = await _load_reserved_categories(db)
    for name in reserved:
        counts.setdefault(name, 0)
    items = [{"name": name, "count": counts[name]} for name in sorted(counts, key=lambda n: (-counts[n], n))]
    return {"ok": True, "count": len(items), "items": items}


@router.post("/categories")
async def create_category(body: CategoryCreate, db: AsyncSession = Depends(get_db)):
    name = (body.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="name required")
    reserved = await _load_reserved_categories(db)
    existing_tags = set()
    for b in (await db.execute(select(Book))).scalars().all():
        for t in (b.tags or []):
            if str(t).strip():
                existing_tags.add(str(t).strip())
    if name not in reserved and name not in existing_tags:
        reserved.append(name)
        await _save_reserved_categories(db, reserved)
        await db.commit()
    return {"ok": True, "name": name}


@router.delete("/categories/{name}")
async def delete_category(name: str, db: AsyncSession = Depends(get_db)):
    """Drop a category name — remove it from reserved list AND every book's tags."""
    n = (name or "").strip()
    if not n:
        raise HTTPException(status_code=400, detail="name required")
    reserved = await _load_reserved_categories(db)
    reserved = [x for x in reserved if x != n]
    await _save_reserved_categories(db, reserved)
    books = (await db.execute(select(Book))).scalars().all()
    for b in books:
        tags = [t for t in (b.tags or []) if t != n]
        if tags != (b.tags or []):
            b.tags = tags
    await db.commit()
    return {"ok": True, "deleted": n}


@router.patch("/categories/{name}")
async def rename_category(name: str, body: CategoryRename, db: AsyncSession = Depends(get_db)):
    old = (name or "").strip()
    new = (body.new_name or "").strip()
    if not old or not new:
        raise HTTPException(status_code=400, detail="name required")
    if old == new:
        return {"ok": True, "renamed": False}
    reserved = await _load_reserved_categories(db)
    reserved = [new if x == old else x for x in reserved]
    await _save_reserved_categories(db, reserved)
    books = (await db.execute(select(Book))).scalars().all()
    for b in books:
        tags = [new if t == old else t for t in (b.tags or [])]
        # deduplicate while keeping order
        seen: set = set()
        deduped: list = []
        for t in tags:
            if t not in seen:
                seen.add(t)
                deduped.append(t)
        if deduped != (b.tags or []):
            b.tags = deduped
    await db.commit()
    return {"ok": True, "renamed": True, "from": old, "to": new}


@router.post("/{book_id}/preread")
async def trigger_preread(book_id: str, chapter: int, db: AsyncSession = Depends(get_db)):
    """Fire-and-forget: preread current + next chapter (both idempotent via preread_at).
    Client calls this when a chapter is opened; runs in the background, no waiting."""
    bid = parse_uuid(book_id, "book_id")
    book = (await db.execute(select(Book).where(Book.id == bid))).scalar_one_or_none()
    if not book:
        raise HTTPException(status_code=404, detail="book not found")
    async def _run():
        try:
            await preread_current_and_next(str(bid), int(chapter))
        except Exception as exc:
            print(f"[preread] background failed book={bid} ch={chapter}: {exc!r}")
    asyncio.create_task(_run())
    return {"ok": True, "queued": True, "book_id": book_id, "chapter": chapter}
