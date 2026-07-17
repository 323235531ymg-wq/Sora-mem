"""Append backfill_memory_source_embeddings to memory_maintenance.py."""

filepath = "app/utils/memory_maintenance.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

# Check sqlalchemy text is imported
if "from sqlalchemy" not in code or "text" not in code:
    # Add text import
    code = code.replace(
        "from sqlalchemy import select, or_",
        "from sqlalchemy import select, or_, text as sa_text",
        1,
    )

new_func = '''


async def backfill_memory_source_embeddings(db: AsyncSession, batch_limit: int = EMBEDDING_BACKFILL_BATCH) -> dict:
    """Re-embed memory_sources whose vector is missing or stale."""
    from sqlalchemy import text as sa_text

    _, current_model = await get_embedding_and_model("")
    if not current_model:
        return {"checked": 0, "updated": 0, "skipped": 0, "reason": "embedding_model_not_configured"}

    result = await db.execute(
        sa_text("""
            SELECT id, context_text, quote
            FROM memory_sources
            WHERE capture_status = 'complete'
              AND (embedding IS NULL OR embedding_model IS NULL OR embedding_model != :current_model)
            ORDER BY created_at ASC
            LIMIT :batch_limit
        """),
        {"current_model": current_model, "batch_limit": max(1, batch_limit)},
    )
    rows = result.fetchall()

    updated = 0
    skipped = 0
    for row in rows:
        data = row._mapping
        embed_text = (data["context_text"] or data["quote"] or "").strip()
        if not embed_text:
            skipped += 1
            continue
        embedding, model = await get_embedding_and_model(embed_text)
        if embedding is None:
            skipped += 1
            continue
        if len(embedding) != EXPECTED_EMBEDDING_DIM:
            log_memory_error("source_embedding_dimension_mismatch", {
                "source_id": str(data["id"]), "model": model,
                "dimension": len(embedding), "expected": EXPECTED_EMBEDDING_DIM,
            })
            break
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        await db.execute(
            sa_text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
            {"vec": vec_str, "model": model, "sid": str(data["id"])},
        )
        updated += 1

    await db.flush()
    return {"checked": len(rows), "updated": updated, "skipped": skipped, "model": current_model}
'''

code = code.rstrip() + new_func

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print("OK: backfill_memory_source_embeddings appended")
