BEGIN;

CREATE TABLE IF NOT EXISTS memory_sources (
    id UUID PRIMARY KEY,
    memory_id UUID NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    conversation_id UUID NULL REFERENCES conversations(id) ON DELETE SET NULL,
    source_message_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    source_type TEXT NOT NULL DEFAULT 'chat',
    quote TEXT NOT NULL DEFAULT '',
    context_before TEXT NOT NULL DEFAULT '',
    context_after TEXT NOT NULL DEFAULT '',
    context_text TEXT NOT NULL DEFAULT '',
    conversation_summary TEXT NOT NULL DEFAULT '',
    derived_from_memory_id UUID NULL,
    derived_from_memory_content TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE memory_sources
    ADD COLUMN IF NOT EXISTS conversation_summary TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS derived_from_memory_id UUID NULL,
    ADD COLUMN IF NOT EXISTS derived_from_memory_content TEXT NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS anchor_message_id UUID NULL REFERENCES messages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS assistant_message_id UUID NULL REFERENCES messages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS capture_status TEXT NOT NULL DEFAULT 'complete',
    ADD COLUMN IF NOT EXISTS capture_error TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS ix_memory_sources_memory_id
    ON memory_sources(memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_conversation_id
    ON memory_sources(conversation_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_derived_from_memory_id
    ON memory_sources(derived_from_memory_id);
CREATE INDEX IF NOT EXISTS ix_memory_sources_pending_capture
    ON memory_sources(conversation_id, anchor_message_id)
    WHERE capture_status = 'pending_assistant';

CREATE TABLE IF NOT EXISTS memory_consolidation_retries (
    scope_key TEXT PRIMARY KEY,
    project_id UUID NULL REFERENCES projects(id) ON DELETE CASCADE,
    attempts INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    next_retry_at TIMESTAMPTZ NULL,
    last_error TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_memory_consolidation_retries_due
    ON memory_consolidation_retries(status, next_retry_at);

CREATE TABLE IF NOT EXISTS diary_material_cache (
    cache_key TEXT PRIMARY KEY,
    entry_type TEXT NOT NULL,
    conversation_id UUID,
    period_start TIMESTAMPTZ NOT NULL,
    period_end TIMESTAMPTZ NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    raw_chars INTEGER NOT NULL DEFAULT 0,
    material TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_diary_material_cache_expires_at
    ON diary_material_cache(expires_at);

COMMIT;
