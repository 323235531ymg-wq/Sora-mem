"""Patch project_files.py: replace search_project_files with dual-channel (vector + keyword)."""

filepath = "app/routers/project_files.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

old_func = '''@router.get("/search/")
async def search_project_files(
    q: str,
    project_id: Optional[str] = None,
    limit: int = 5,
    db: AsyncSession = Depends(get_db),
):
    embedding, emb_model = await get_embedding_and_model(q)
    if embedding is None:
        raise HTTPException(status_code=400, detail="Embedding unavailable")

    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"

    if project_id:
        sql = text("""
            SELECT
                pfc.id,
                pfc.file_id,
                pfc.chunk_index,
                pfc.content,
                pf.filename,
                pf.summary,
                pf.project_id
            FROM project_file_chunks pfc
            JOIN project_files pf ON pf.id = pfc.file_id
            WHERE pf.project_id = :pid
                AND pfc.embedding IS NOT NULL
                AND pfc.embedding_model = :embedding_model
                AND (pfc.embedding <=> CAST(:vec AS vector)) < :distance_threshold
            ORDER BY pfc.embedding <=> CAST(:vec AS vector)
            LIMIT :limit
        """)
        params = {"pid": str(parse_uuid(project_id, "project id")), "vec": vec_str, "limit": limit, "distance_threshold": PROJECT_FILE_DISTANCE_THRESHOLD}
    else:
        sql = text("""
            SELECT
                pfc.id,
                pfc.file_id,
                pfc.chunk_index,
                pfc.content,
                pf.filename,
                pf.summary,
                pf.project_id
            FROM project_file_chunks pfc
            JOIN project_files pf ON pf.id = pfc.file_id
              WHERE pfc.embedding IS NOT NULL
                AND (pfc.embedding <=> CAST(:vec AS vector)) < :distance_threshold
            ORDER BY pfc.embedding <=> CAST(:vec AS vector)
            LIMIT :limit
        """)
        params = {"vec": vec_str, "limit": limit, "distance_threshold": PROJECT_FILE_DISTANCE_THRESHOLD}

    result = await db.execute(sql, params)
    rows = result.fetchall()

    return [
        {
            "chunk_id": str(row._mapping["id"]),
            "file_id": str(row._mapping["file_id"]),
            "chunk_index": row._mapping["chunk_index"],
            "content": row._mapping["content"],
            "filename": row._mapping["filename"],
            "summary": row._mapping["summary"],
            "project_id": str(row._mapping["project_id"]) if row._mapping["project_id"] else None,
        }
        for row in rows
    ]'''

new_func = '''@router.get("/search/")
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
        t.strip() for t in cleaned.replace("\\u3002", " ").replace("\\uff0c", " ")
        .replace("\\u3001", " ").replace("\\uff1a", " ").replace(":", " ").split()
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
            kw_params[key] = f"%{token}%"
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
    return ranked'''

if old_func not in code:
    print("ERROR: old function not found in code")
    exit(1)

code = code.replace(old_func, new_func)

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print("OK: search_project_files patched to dual-channel")
