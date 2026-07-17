import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models.memory import Memory
from app.models.diary import Diary
from app.models.project_file import ProjectFileChunk
from app.utils.embedding import get_embedding


TARGETS = {
    "memories": (Memory, lambda row: row.content),
    "diary": (Diary, lambda row: row.content),
    "project_file_chunks": (ProjectFileChunk, lambda row: row.content),
}


async def rebuild_target(db, name: str, mode: str, limit: int | None, sleep_seconds: float):
    model, text_getter = TARGETS[name]
    stmt = select(model)
    if mode == "missing":
        stmt = stmt.where(model.embedding == None)
    if limit:
        stmt = stmt.limit(limit)

    rows = (await db.execute(stmt)).scalars().all()
    stats = {"scanned": 0, "updated": 0, "failed": 0}

    for row in rows:
        stats["scanned"] += 1
        text = (text_getter(row) or "").strip()
        if not text:
            stats["failed"] += 1
            print(f"[{name}] skip empty text id={row.id}")
            continue

        embedding = await get_embedding(text)
        if embedding:
            row.embedding = embedding
            stats["updated"] += 1
            print(f"[{name}] updated id={row.id} dim={len(embedding)}")
        else:
            stats["failed"] += 1
            print(f"[{name}] failed id={row.id}")

        await asyncio.sleep(sleep_seconds)

    await db.commit()
    print(f"[{name}] done {stats}")
    return stats


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["missing", "all"], default="missing")
    parser.add_argument("--targets", nargs="+", choices=list(TARGETS), default=list(TARGETS))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--sleep", type=float, default=0.3)
    args = parser.parse_args()

    async with AsyncSessionLocal() as db:
        all_stats = {}
        for target in args.targets:
            all_stats[target] = await rebuild_target(
                db,
                target,
                args.mode,
                args.limit or None,
                args.sleep,
            )

    print({"ok": True, "mode": args.mode, "stats": all_stats})


if __name__ == "__main__":
    asyncio.run(main())
