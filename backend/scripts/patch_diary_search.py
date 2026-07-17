"""Patch diary.py: replace search_diary with dual-channel (vector + keyword)."""
import re

filepath = "app/routers/diary.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

old_func = '''@router.get("/search")
async def search_diary(q: str, limit: int = 5, db: AsyncSession = Depends(get_db)):
    embedding, emb_model = await get_embedding_and_model(q)
    if embedding is None:
        raise HTTPException(status_code=503, detail="Embedding unavailable")

    vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
    sql = text("""
        SELECT
            id,
            entry_type,
            title,
            content,
            mood,
            mood_score,
            tags,
            period_start,
            period_end,
            date,
            created_at,
            updated_at
        FROM diary
        WHERE embedding IS NOT NULL
          AND embedding_model = :embedding_model
          AND (embedding <=> CAST(:vec AS vector)) < :distance_threshold
        ORDER BY embedding <=> CAST(:vec AS vector)
        LIMIT :limit
    """)
    result = await db.execute(sql, {"vec": vec_str, "limit": limit, "distance_threshold": 0.5, "embedding_model": emb_model})
    rows = result.fetchall()
    return [
        {
            "id": str(row._mapping["id"]),
            "entry_type": row._mapping["entry_type"],
            "title": row._mapping["title"],
            "content": row._mapping["content"],
            "mood": row._mapping["mood"],
            "mood_score": row._mapping["mood_score"],
            "tags": row._mapping["tags"] or [],
            "period_start": row._mapping["period_start"].isoformat() if row._mapping["period_start"] else None,
            "period_end": row._mapping["period_end"].isoformat() if row._mapping["period_end"] else None,
            "date": row._mapping["date"].isoformat() if row._mapping["date"] else None,
            "created_at": row._mapping["created_at"].isoformat() if row._mapping["created_at"] else None,
            "updated_at": row._mapping["updated_at"].isoformat() if row._mapping["updated_at"] else None,
        }
        for row in rows
    ]'''

new_func = '''@router.get("/search")
async def search_diary(q: str, limit: int = 5, db: AsyncSession = Depends(get_db)):
    cleaned = (q or "").strip()
    if not cleaned:
        raise HTTPException(status_code=400, detail="Query must not be empty")

    safe_limit = max(1, min(limit, 20))
    candidate_limit = max(safe_limit * 5, 20)

    tokens = [
        t.strip() for t in cleaned.replace("\\u3002", " ").replace("\\uff0c", " ")
        .replace("\\u3001", " ").replace("\\uff1a", " ").replace(":", " ").split()
        if len(t.strip()) >= 2
    ]

    candidates: dict[str, dict] = {}

    embedding, emb_model = await get_embedding_and_model(cleaned)
    if embedding is not None:
        vec_str = "[" + ",".join(str(x) for x in embedding) + "]"
        vec_sql = text("""
            SELECT id, entry_type, title, content, mood, mood_score, tags,
                   period_start, period_end, date, created_at, updated_at,
                   embedding <=> CAST(:vec AS vector) AS distance
            FROM diary
            WHERE embedding IS NOT NULL
              AND embedding_model = :embedding_model
              AND (embedding <=> CAST(:vec AS vector)) < :distance_threshold
            ORDER BY embedding <=> CAST(:vec AS vector)
            LIMIT :candidate_limit
        """)
        result = await db.execute(vec_sql, {
            "vec": vec_str, "candidate_limit": candidate_limit,
            "distance_threshold": 0.55, "embedding_model": emb_model,
        })
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            dist = float(m["distance"])
            candidates[rid] = {
                "id": rid, "entry_type": m["entry_type"], "title": m["title"],
                "content": m["content"], "mood": m["mood"], "mood_score": m["mood_score"],
                "tags": m["tags"] or [],
                "period_start": m["period_start"].isoformat() if m["period_start"] else None,
                "period_end": m["period_end"].isoformat() if m["period_end"] else None,
                "date": m["date"].isoformat() if m["date"] else None,
                "created_at": m["created_at"].isoformat() if m["created_at"] else None,
                "updated_at": m["updated_at"].isoformat() if m["updated_at"] else None,
                "vector_score": max(0.0, min(1.0 - dist, 1.0)),
                "keyword_score": 0.0,
            }

    if tokens:
        kw_clauses = []
        kw_params: dict = {"candidate_limit": candidate_limit}
        for i, token in enumerate(tokens[:8]):
            key = f"kw{i}"
            kw_params[key] = f"%{token}%"
            kw_clauses.append(f"(title ILIKE :{key} OR content ILIKE :{key} OR mood ILIKE :{key})")
        kw_sql = text(f"""
            SELECT id, entry_type, title, content, mood, mood_score, tags,
                   period_start, period_end, date, created_at, updated_at
            FROM diary
            WHERE {" OR ".join(kw_clauses)}
            ORDER BY date DESC NULLS LAST, created_at DESC
            LIMIT :candidate_limit
        """)
        result = await db.execute(kw_sql, kw_params)
        for row in result.fetchall():
            m = row._mapping
            rid = str(m["id"])
            hits = sum(
                1 for token in tokens[:8]
                for field in [m["title"] or "", m["content"] or "", m["mood"] or ""]
                if token.lower() in field.lower()
            )
            ks = min(hits / max(len(tokens[:8]), 1), 1.0)
            if rid in candidates:
                candidates[rid]["keyword_score"] = ks
            else:
                candidates[rid] = {
                    "id": rid, "entry_type": m["entry_type"], "title": m["title"],
                    "content": m["content"], "mood": m["mood"], "mood_score": m["mood_score"],
                    "tags": m["tags"] or [],
                    "period_start": m["period_start"].isoformat() if m["period_start"] else None,
                    "period_end": m["period_end"].isoformat() if m["period_end"] else None,
                    "date": m["date"].isoformat() if m["date"] else None,
                    "created_at": m["created_at"].isoformat() if m["created_at"] else None,
                    "updated_at": m["updated_at"].isoformat() if m["updated_at"] else None,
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

print("OK: search_diary patched to dual-channel")
