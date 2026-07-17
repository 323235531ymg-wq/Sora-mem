"""Fix: unpack require_diary_embedding tuple in all diary generation paths."""

filepath = "app/routers/diary.py"

with open(filepath, "r", encoding="utf-8") as f:
    code = f.read()

fixes = 0

# Fix 1-4: Change "embedding = await require_diary_embedding(" to unpack tuple
old_single = "embedding = await require_diary_embedding(payload[\"content\"])"
new_single = "embedding, emb_model = await require_diary_embedding(payload[\"content\"])"
count = code.count(old_single)
if count > 0:
    code = code.replace(old_single, new_single)
    fixes += count
    print(f"Fix unpack: {count} occurrences")

# Fix 5: inline assignment at update_diary
old_inline = '        entry.embedding = await require_diary_embedding(entry.content)'
new_inline = '''        embedding, emb_model = await require_diary_embedding(entry.content)
        entry.embedding = embedding
        entry.embedding_model = emb_model'''
if old_inline in code:
    code = code.replace(old_inline, new_inline, 1)
    fixes += 1
    print("Fix inline update_diary: OK")

# Fix 6: Add embedding_model to daily Diary() constructor and update
# Daily update path: "entry.embedding = embedding" without embedding_model
old_daily_update = '''        entry.embedding = embedding
    else:
        entry = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=payload["mood_score"],
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="daily",
            embedding=embedding,
        )'''
new_daily_update = '''        entry.embedding = embedding
        entry.embedding_model = emb_model
    else:
        entry = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=payload["mood_score"],
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="daily",
            embedding=embedding,
            embedding_model=emb_model,
        )'''
if old_daily_update in code:
    code = code.replace(old_daily_update, new_daily_update, 1)
    fixes += 1
    print("Fix daily diary: OK")

# Fix 7: Weekly
old_weekly = '''        weekly.embedding = embedding
    else:
        weekly = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=max(0.0, min(avg_mood, 1.0)),
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="weekly",
            embedding=embedding,
        )'''
new_weekly = '''        weekly.embedding = embedding
        weekly.embedding_model = emb_model
    else:
        weekly = Diary(
            title=payload["title"],
            content=payload["content"],
            mood=payload["mood"],
            mood_score=max(0.0, min(avg_mood, 1.0)),
            date=diary_period_anchor(start_utc),
            period_start=start_utc,
            period_end=end_utc,
            tags=[],
            entry_type="weekly",
            embedding=embedding,
            embedding_model=emb_model,
        )'''
if old_weekly in code:
    code = code.replace(old_weekly, new_weekly, 1)
    fixes += 1
    print("Fix weekly diary: OK")

# Fix 8: Monthly — find pattern
# Monthly update: monthly.embedding = embedding
old_monthly_assign = "        monthly.embedding = embedding"
if old_monthly_assign in code and "monthly.embedding_model = emb_model" not in code:
    code = code.replace(old_monthly_assign, old_monthly_assign + "\n        monthly.embedding_model = emb_model", 1)
    fixes += 1
    print("Fix monthly update: OK")

# Monthly constructor: embedding=embedding in Diary with entry_type="monthly"
old_monthly_ctor = '''            entry_type="monthly",
            embedding=embedding,
        )'''
new_monthly_ctor = '''            entry_type="monthly",
            embedding=embedding,
            embedding_model=emb_model,
        )'''
if old_monthly_ctor in code:
    code = code.replace(old_monthly_ctor, new_monthly_ctor, 1)
    fixes += 1
    print("Fix monthly constructor: OK")

# Fix 9: Yearly
old_yearly_assign = "        yearly.embedding = embedding"
if old_yearly_assign in code and "yearly.embedding_model = emb_model" not in code:
    code = code.replace(old_yearly_assign, old_yearly_assign + "\n        yearly.embedding_model = emb_model", 1)
    fixes += 1
    print("Fix yearly update: OK")

old_yearly_ctor = '''            entry_type="yearly",
            embedding=embedding,
        )'''
new_yearly_ctor = '''            entry_type="yearly",
            embedding=embedding,
            embedding_model=emb_model,
        )'''
if old_yearly_ctor in code:
    code = code.replace(old_yearly_ctor, new_yearly_ctor, 1)
    fixes += 1
    print("Fix yearly constructor: OK")

with open(filepath, "w", encoding="utf-8") as f:
    f.write(code)

print(f"\nDone: {fixes} fixes applied")
