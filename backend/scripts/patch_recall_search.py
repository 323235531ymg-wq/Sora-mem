"""Patch recall_memory_sources in memory_gateway.py:
Add direct source search (vector + keyword) alongside memory-based search.
"""

filepath = "app/services/memory_gateway.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

# Replace the query branch + where_parts construction to include direct source search
old_block = '''    elif query and str(query).strip():
        search_result = await search_memories(
            db=db,
            query=str(query).strip(),
            project_id=project_id,
            limit=safe_limit,
            mode="tool",
        )
        target_memory_ids = [str(memory.id) for memory in search_result.memories]
        skip_touch = True

    params: dict[str, Any] = {"limit": safe_limit}
    where_parts: list[str] = []
    if source_id:
        try:
            params["source_id"] = str(uuid.UUID(str(source_id)))
            where_parts.append("ms.id = CAST(:source_id AS uuid)")
        except ValueError:
            return {"ok": False, "reason": "invalid_source_id", "count": 0, "items": []}
    elif target_memory_ids:
        placeholders = []
        for idx, mid in enumerate(target_memory_ids):
            key = f"memory_id_{idx}"
            params[key] = mid
            placeholders.append(f"CAST(:{key} AS uuid)")
        source_predicate = (
            f"(ms.memory_id IN ({', '.join(placeholders)}) "
            f"OR ms.derived_from_memory_id IN ({', '.join(placeholders)}))"
        )
        where_parts.append(source_predicate)
    else:
        return {"ok": True, "reason": "no_sources", "count": 0, "items": []}'''

new_block = '''    elif query and str(query).strip():
        search_result = await search_memories(
            db=db,
            query=str(query).strip(),
            project_id=project_id,
            limit=safe_limit,
            mode="tool",
        )
        target_memory_ids = [str(memory.id) for memory in search_result.memories]
        skip_touch = True

    direct_source_ids: list[str] = []
    if query and str(query).strip() and not source_id and not memory_id:
        cleaned_query = str(query).strip()
        ds_candidate_limit = max(safe_limit * 3, 10)
        embedding, emb_model = await get_embedding_and_model(cleaned_query)
        if embedding is not None:
            vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
            vec_result = await db.execute(
                text("""
                    SELECT ms.id
                    FROM memory_sources ms
                    WHERE ms.embedding IS NOT NULL
                      AND ms.embedding_model = :emb_model
                      AND ms.capture_status = 'complete'
                      AND (ms.embedding <=> CAST(:vec AS vector)) < 0.55
                    ORDER BY ms.embedding <=> CAST(:vec AS vector)
                    LIMIT :ds_limit
                """),
                {"vec": vec_str, "emb_model": emb_model, "ds_limit": ds_candidate_limit},
            )
            direct_source_ids.extend(str(r._mapping["id"]) for r in vec_result.fetchall())
        tokens = [
            t.strip() for t in cleaned_query.replace("。", " ").replace("，", " ")
            .replace("、", " ").replace("：", " ").replace(":", " ").split()
            if len(t.strip()) >= 2
        ]
        if tokens:
            kw_params: dict[str, Any] = {"ds_limit": ds_candidate_limit}
            kw_clauses = []
            for ki, token in enumerate(tokens[:6]):
                kk = f"src_kw{ki}"
                kw_params[kk] = f"%{token}%"
                kw_clauses.append(f"(ms.context_text ILIKE :{kk} OR ms.quote ILIKE :{kk} OR ms.conversation_summary ILIKE :{kk})")
            kw_result = await db.execute(
                text(f"""
                    SELECT ms.id FROM memory_sources ms
                    WHERE ms.capture_status = 'complete' AND ({" OR ".join(kw_clauses)})
                    ORDER BY ms.created_at DESC
                    LIMIT :ds_limit
                """),
                kw_params,
            )
            for r in kw_result.fetchall():
                sid = str(r._mapping["id"])
                if sid not in direct_source_ids:
                    direct_source_ids.append(sid)

    params: dict[str, Any] = {"limit": safe_limit}
    where_parts: list[str] = []
    if source_id:
        try:
            params["source_id"] = str(uuid.UUID(str(source_id)))
            where_parts.append("ms.id = CAST(:source_id AS uuid)")
        except ValueError:
            return {"ok": False, "reason": "invalid_source_id", "count": 0, "items": []}
    elif target_memory_ids or direct_source_ids:
        predicates = []
        if target_memory_ids:
            placeholders = []
            for idx, mid in enumerate(target_memory_ids):
                key = f"memory_id_{idx}"
                params[key] = mid
                placeholders.append(f"CAST(:{key} AS uuid)")
            predicates.append(
                f"(ms.memory_id IN ({', '.join(placeholders)}) "
                f"OR ms.derived_from_memory_id IN ({', '.join(placeholders)}))"
            )
        if direct_source_ids:
            ds_placeholders = []
            for idx, sid in enumerate(direct_source_ids):
                key = f"ds_id_{idx}"
                params[key] = sid
                ds_placeholders.append(f"CAST(:{key} AS uuid)")
            predicates.append(f"ms.id IN ({', '.join(ds_placeholders)})")
        where_parts.append(f"({' OR '.join(predicates)})")
    else:
        return {"ok": True, "reason": "no_sources", "count": 0, "items": []}'''

if old_block in code:
    code = code.replace(old_block, new_block, 1)
    print("Patch (recall dual-channel): OK")
else:
    print("ERROR: old block not found")
    exit(1)

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print("Done")
