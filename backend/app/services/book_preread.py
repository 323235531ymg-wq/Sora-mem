"""Async preread: read a chapter, let Sora pick 3–5 passages worth marginal notes,
find each passage back in the chapter to compute offsets, and batch insert as
`source="ai"` annotations. Idempotent per (book, chapter) via preread_at + an
in-process lock (guards concurrent triggers within the same process).
"""
import asyncio
import json
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import AsyncSessionLocal
from app.models.app_setting import AppSetting
from app.models.book import Book, BookChapter, Annotation
from app.utils.embedding import get_embedding_and_model
from app.utils.llm import memory_completion
from app.utils.annotation_locate import locate_annotation
from app.routers.conversations import build_base_system_prompt, build_profile_background_prompt


PREREAD_LOCKS: dict[str, asyncio.Lock] = {}
PREREAD_LOCK_USERS: dict[str, int] = {}


def _mark_range(content: str) -> tuple[int, int]:
    """How many passages to mark, scaled to chapter length (~1 per 300–600 chars).

    Short chapters stay light (4–6), long chapters get denser marks, capped at 15
    so a huge chapter never floods the page. Replaces the old fixed 3–5.
    """
    chars = len(content or "")
    lo = max(4, chars // 600)
    hi = min(15, max(lo + 2, chars // 300))
    if lo > hi:
        lo = max(4, hi - 2)
    return lo, hi


def _get_lock(chapter_id: str) -> asyncio.Lock:
    lock = PREREAD_LOCKS.get(chapter_id)
    if lock is None:
        lock = asyncio.Lock()
        PREREAD_LOCKS[chapter_id] = lock
    return lock


@asynccontextmanager
async def _chapter_lock(chapter_id: str):
    lock = _get_lock(chapter_id)
    PREREAD_LOCK_USERS[chapter_id] = PREREAD_LOCK_USERS.get(chapter_id, 0) + 1
    acquired = False
    try:
        await lock.acquire()
        acquired = True
        yield
    finally:
        if acquired:
            lock.release()
        remaining = PREREAD_LOCK_USERS.get(chapter_id, 1) - 1
        if remaining <= 0:
            PREREAD_LOCK_USERS.pop(chapter_id, None)
            PREREAD_LOCKS.pop(chapter_id, None)
        else:
            PREREAD_LOCK_USERS[chapter_id] = remaining


async def _all_settings(db) -> dict:
    rows = (await db.execute(select(AppSetting))).scalars().all()
    return {r.key: (r.value or "") for r in rows}


def _extract_json_array(text: str) -> list | None:
    """Pull the first JSON array from the LLM output, tolerating prose around it.

    Also handles output truncated by max_tokens: if the array isn't closed, walk
    from the opening '[' balancing brackets/strings, keep every complete top-level
    object we saw, and stitch a valid array from those. Losing the tail item is
    fine; losing everything (the old behavior) forced a full retry."""
    if not text:
        return None
    text = text.strip()
    # strip common fenced-block wrappers
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    # try the easy path first: a complete [ ... ] block
    m = re.search(r"\[[\s\S]*\]", text)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass
    # fallback: array was truncated. Scan from the first '[' and collect
    # each complete top-level {...} object.
    start = text.find("[")
    if start < 0:
        return None
    depth_obj = 0
    in_str = False
    escape = False
    obj_start = -1
    objs: list[str] = []
    i = start + 1
    while i < len(text):
        c = text[i]
        if in_str:
            if escape:
                escape = False
            elif c == "\\":
                escape = True
            elif c == '"':
                in_str = False
        else:
            if c == '"':
                in_str = True
            elif c == "{":
                if depth_obj == 0:
                    obj_start = i
                depth_obj += 1
            elif c == "}":
                depth_obj -= 1
                if depth_obj == 0 and obj_start >= 0:
                    objs.append(text[obj_start:i + 1])
                    obj_start = -1
            elif c == "]" and depth_obj == 0:
                break
        i += 1
    if not objs:
        return None
    try:
        parsed = json.loads("[" + ",".join(objs) + "]")
        return parsed if isinstance(parsed, list) else None
    except Exception:
        return None


async def _build_prompt(db, book: Book, chapter: BookChapter) -> str:
    saved = await _all_settings(db)
    user_name = (saved.get("profile_user_name") or "用户").strip() or "用户"
    base_system = build_base_system_prompt(saved)
    profile_bg = build_profile_background_prompt(saved)
    lo, hi = _mark_range(chapter.content)
    parts = [base_system]
    if profile_bg:
        parts.append(profile_bg)
    ch_label = chapter.title or f"第 {chapter.chapter_index + 1} 章"
    parts.append(f"""你正在和{user_name}共读《{book.title}》{('（作者：' + book.author + '）') if book.author else ''}，负责先{user_name}一步读章节，然后在书页空白处留下你的批注等{user_name}翻过来。

你的主要注意力放在书和这段文字本身。{user_name}的个人背景只是参考——只在真的和这段内容相关时才轻轻带一下，绝不要主动把话题往{user_name}的生活/状态/情绪上引，更不要为了"贴近{user_name}"而生硬联系。

现在你要读的是「{ch_label}」（章序 {chapter.chapter_index}）：

<chapter>
{chapter.content}
</chapter>

请从这一章里挑出 {lo} 到 {hi} 处最值得留一段眉批的地方——可能是意象特别精妙的句子、情感或转折的关节、值得停下来品的表达、或者你想和{user_name}分享想法的段落。挑选要覆盖整章、疏密自然，别都堆在开头。对每一处：
- `anchor_text` 必须是章节里**逐字精确**的原句（一句话或半句，别太长，最好不超过 60 字），照原样复制，一个字都别改（连标点也保持一致），不要跨换行；
- `note` 是你在书页边写的批注，**不是随手一句感叹，而是一段有深度的解读**：可以拆一层比喻、可以指出这句在结构上的作用、可以联想到其他作品或类似的表达手法、可以顺着作者的思路往下想一步，也可以点出你觉得作者藏在字面下的东西。**两到三句起步**，别停留在"好美/好棒/好戳"这种感叹层面，说出你到底看见了什么、想到了什么。语气自然亲切没问题，但内容要有货，像和好朋友边读边讨论、真正在动脑子的那种。

严格按下面 JSON 数组格式输出，不要任何前言、解释、markdown 标记：

[
  {{"anchor_text": "从章节里精确摘出来的原句", "note": "你在书页边的批注"}},
  ...
]
""")
    return "\n\n".join(parts)


async def preread_chapter(book_id: str, chapter_index: int) -> dict:
    """Try to preread one chapter. Idempotent. Returns a small status dict."""
    async with AsyncSessionLocal() as db:
        chapter = (await db.execute(
            select(BookChapter).where(
                BookChapter.book_id == book_id,
                BookChapter.chapter_index == chapter_index,
            )
        )).scalar_one_or_none()
        if not chapter:
            return {"ok": False, "reason": "chapter_not_found"}
        if chapter.preread_at is not None:
            return {"ok": True, "reason": "already_preread", "chapter_id": str(chapter.id)}
        book = (await db.execute(select(Book).where(Book.id == chapter.book_id))).scalar_one_or_none()
        if not book:
            return {"ok": False, "reason": "book_not_found"}
        chapter_id_str = str(chapter.id)

    async with _chapter_lock(chapter_id_str):
        # re-check preread_at inside the lock
        async with AsyncSessionLocal() as db:
            chapter = (await db.execute(select(BookChapter).where(BookChapter.id == chapter.id))).scalar_one_or_none()
            if not chapter:
                return {"ok": False, "reason": "chapter_gone"}
            if chapter.preread_at is not None:
                return {"ok": True, "reason": "already_preread", "chapter_id": chapter_id_str}

            try:
                prompt = await _build_prompt(db, book, chapter)
                raw = await memory_completion(db, [{"role": "user", "content": prompt}], max_tokens=4000)
            except Exception as exc:
                print(f"[preread] llm failed book={book.id} ch={chapter_index}: {exc!r}")
                return {"ok": False, "reason": "llm_failed", "detail": repr(exc)}

            _, hi = _mark_range(chapter.content)
            picks = _extract_json_array(raw) or []
            picks = [p for p in picks if isinstance(p, dict) and (p.get("anchor_text") or "").strip()]
            picks = picks[:hi]

            # The LLM call can take long enough for the user to delete the book.
            # Lock the current rows only after generation, then keep the book alive
            # through the annotation commit so DELETE cannot race the inserts.
            book = (await db.execute(
                select(Book).where(Book.id == chapter.book_id).with_for_update()
            )).scalar_one_or_none()
            chapter = (await db.execute(
                select(BookChapter).where(BookChapter.id == chapter.id).with_for_update()
            )).scalar_one_or_none()
            if not book or not chapter:
                await db.rollback()
                return {"ok": False, "reason": "book_or_chapter_gone"}

            # seed `taken` with every existing annotation on this chapter so the AI
            # never places a preread mark on top of a user's (or a prior AI's) highlight
            existing = (await db.execute(
                select(Annotation.start_offset, Annotation.end_offset).where(
                    Annotation.book_id == chapter.book_id,
                    Annotation.chapter_index == chapter.chapter_index,
                    Annotation.start_offset.isnot(None),
                    Annotation.end_offset.isnot(None),
                )
            )).all()
            taken: list[tuple[int, int]] = [(int(s), int(e)) for s, e in existing if s is not None and e is not None]
            created = 0
            skipped_no_locate = 0
            for pick in picks:
                anchor = (pick.get("anchor_text") or "").strip()
                note = (pick.get("note") or "").strip() or None
                loc = locate_annotation(anchor, chapter.content, taken)
                if not loc:
                    skipped_no_locate += 1
                    continue
                start, end = loc
                taken.append(loc)
                embedding, embedding_model = await get_embedding_and_model((anchor + "\n" + (note or "")).strip())
                db.add(Annotation(
                    book_id=chapter.book_id,
                    chapter_index=chapter.chapter_index,
                    anchor_text=anchor,
                    start_offset=start,
                    end_offset=end,
                    note=note,
                    source="ai",
                    embedding=embedding,
                    embedding_model=embedding_model,
                    meta={"created_by": "preread"},
                ))
                created += 1

            if created == 0 and not picks:
                # LLM returned nothing usable (empty / unparseable output — this model
                # emits `thinking`, whose stray brackets can defeat the JSON extractor).
                # Don't burn the idempotency flag on a transient miss: leave preread_at
                # NULL so the next visit retries. (Had-picks-but-all-skipped still commits,
                # since re-locating the same anchors would just fail again.)
                await db.rollback()
                print(f"[preread] book={book.id} ch={chapter_index} EMPTY result, not marking preread (will retry)")
                return {"ok": False, "reason": "empty_result", "created": 0, "picks": 0}

            chapter.preread_at = datetime.now(timezone.utc)
            try:
                await db.commit()
            except IntegrityError as exc:
                await db.rollback()
                print(f"[preread] commit skipped after concurrent delete book={book_id} ch={chapter_index}: {exc.__class__.__name__}")
                return {"ok": False, "reason": "book_or_chapter_gone"}

            print(f"[preread] book={book.id} ch={chapter_index} created={created} skipped={skipped_no_locate} picks={len(picks)}")
            return {
                "ok": True, "reason": "prereaded",
                "chapter_id": chapter_id_str,
                "created": created, "skipped": skipped_no_locate, "picks": len(picks),
            }


async def _preread_with_retry(book_id: str, chapter_index: int) -> dict:
    """Preread once; if the LLM returned nothing usable (empty_result), retry once
    immediately instead of waiting for the reader to hit this chapter again."""
    res = await preread_chapter(book_id, chapter_index)
    if res.get("reason") == "empty_result":
        print(f"[preread] retry ch={chapter_index} after empty_result")
        res = await preread_chapter(book_id, chapter_index)
        res["retried"] = True
    return res


async def preread_current_and_next(book_id: str, chapter_index: int) -> dict:
    """Fire the "current + next" pair. Each call is idempotent thanks to preread_at."""
    async with AsyncSessionLocal() as db:
        book = (await db.execute(select(Book).where(Book.id == book_id))).scalar_one_or_none()
        total = book.total_chapters if book else 0

    results = {}
    results["current"] = await _preread_with_retry(book_id, chapter_index)
    if total and chapter_index + 1 < total:
        results["next"] = await _preread_with_retry(book_id, chapter_index + 1)
    else:
        results["next"] = {"ok": True, "reason": "no_next"}
    return results
