"""Backfill source_conversation_id for memories that are missing it.

Strategy: search messages (role=tool) for save_memory results containing the memory content,
then set source_conversation_id to the conversation_id of that message.
"""
import asyncio
import json
from sqlalchemy import text
from app.database import AsyncSessionLocal


async def backfill():
    async with AsyncSessionLocal() as db:
        # Get all non-consolidated memories missing source_conversation_id
        result = await db.execute(text(
            "SELECT id::text AS mid, content FROM memories "
            "WHERE source_conversation_id IS NULL "
            "AND category != 'consolidated' "
            "ORDER BY created_at"
        ))
        memories = result.fetchall()
        print(f"Found {len(memories)} memories missing source_conversation_id")

        updated = 0
        not_found = 0
        for row in memories:
            mid = row._mapping["mid"]
            content = row._mapping["content"]
            # Use first 40 chars as search key (enough to be unique, avoids special chars issues)
            search_key = content[:40].replace("\\", "\\\\").replace("%", "\%").replace("_", "\_")
            
            # Search for tool messages containing this memory content
            msg_result = await db.execute(text(
                "SELECT conversation_id::text AS conv_id, created_at "
                "FROM messages "
                "WHERE role = 'tool' "
                "AND content LIKE :pattern "
                "ORDER BY created_at "
                "LIMIT 1"
            ), {"pattern": f"%{search_key}%"})
            match = msg_result.fetchone()
            
            if match:
                conv_id = match._mapping["conv_id"]
                await db.execute(text(
                    "UPDATE memories SET source_conversation_id = :conv_id "
                    "WHERE id = CAST(:mid AS uuid)"
                ), {"conv_id": conv_id, "mid": mid})
                updated += 1
                print(f"  OK {mid[:8]}... -> conv {conv_id[:8]}... | {content[:40]}")
            else:
                not_found += 1
                print(f"  ?? {mid[:8]}... NOT FOUND | {content[:40]}")

        await db.commit()
        print(f"\nDone: {updated} updated, {not_found} not found")


if __name__ == "__main__":
    asyncio.run(backfill())
