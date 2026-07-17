"""Patch memory_gateway.py:
1. In create_source_row: generate embedding after INSERT when status=complete
2. In complete_pending_memory_sources: generate embedding after UPDATE
"""

filepath = "app/services/memory_gateway.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

patches_applied = 0

# --- Patch 1: create_source_row — add embedding after INSERT for complete sources ---
old_create_return = '''    return {
        "source_id": str(row_id),
        "memory_id": str(memory.id),
        "conversation_id": str(conversation_uuid) if conversation_uuid else None,
        "source_message_ids": source_message_ids,
        "source_type": source_type or "chat",
        "quote": quote,
        "context_before": context_before,
        "context_after": context_after,
        "context_text": stored_context,
        "conversation_title": conversation_title,
        "conversation_summary": conversation_summary,
        "anchor_message_id": anchor_message_id,
        "capture_status": capture_status,
    }'''

new_create_return = '''    if capture_status == "complete":
        embed_text = (stored_context or quote or "").strip()
        if embed_text:
            try:
                emb, emb_model = await get_embedding_and_model(embed_text)
                if emb is not None:
                    vec_str = "[" + ",".join(str(x) for x in emb) + "]"
                    await db.execute(
                        text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
                        {"vec": vec_str, "model": emb_model, "sid": str(row_id)},
                    )
            except Exception:
                pass

    return {
        "source_id": str(row_id),
        "memory_id": str(memory.id),
        "conversation_id": str(conversation_uuid) if conversation_uuid else None,
        "source_message_ids": source_message_ids,
        "source_type": source_type or "chat",
        "quote": quote,
        "context_before": context_before,
        "context_after": context_after,
        "context_text": stored_context,
        "conversation_title": conversation_title,
        "conversation_summary": conversation_summary,
        "anchor_message_id": anchor_message_id,
        "capture_status": capture_status,
    }'''

if old_create_return in code:
    code = code.replace(old_create_return, new_create_return, 1)
    patches_applied += 1
    print("Patch 1 (create_source_row embedding): OK")
else:
    print("Patch 1 (create_source_row embedding): SKIP - pattern not found")

# --- Patch 2: complete_pending_memory_sources — add embedding after UPDATE ---
old_complete_count = '''        if data["source_type"] == "save_memory":
            project_ids.add(str(data["project_id"]) if data["project_id"] else None)
        completed += 1

    return {
        "count": completed,
        "project_ids": sorted(project_ids, key=lambda value: value or ""),
    }


async def settle_pending_memory_sources_user_only('''

new_complete_count = '''        if data["source_type"] == "save_memory":
            project_ids.add(str(data["project_id"]) if data["project_id"] else None)
        completed += 1
        embed_text = (context_text or data["quote"] or "").strip()
        if embed_text:
            try:
                emb, emb_model = await get_embedding_and_model(embed_text)
                if emb is not None:
                    vec_str = "[" + ",".join(str(x) for x in emb) + "]"
                    await db.execute(
                        text("UPDATE memory_sources SET embedding = CAST(:vec AS vector), embedding_model = :model WHERE id = CAST(:sid AS uuid)"),
                        {"vec": vec_str, "model": emb_model, "sid": str(data["id"])},
                    )
            except Exception:
                pass

    return {
        "count": completed,
        "project_ids": sorted(project_ids, key=lambda value: value or ""),
    }


async def settle_pending_memory_sources_user_only('''

if old_complete_count in code:
    code = code.replace(old_complete_count, new_complete_count, 1)
    patches_applied += 1
    print("Patch 2 (complete_pending embedding): OK")
else:
    print("Patch 2 (complete_pending embedding): SKIP - pattern not found")

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print(f"Done: {patches_applied}/2 patches applied")
