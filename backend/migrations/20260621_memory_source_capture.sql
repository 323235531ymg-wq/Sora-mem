BEGIN;

ALTER TABLE memory_sources
    ADD COLUMN IF NOT EXISTS anchor_message_id UUID NULL REFERENCES messages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS assistant_message_id UUID NULL REFERENCES messages(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS capture_status TEXT NOT NULL DEFAULT 'complete',
    ADD COLUMN IF NOT EXISTS capture_error TEXT NOT NULL DEFAULT '';

CREATE INDEX IF NOT EXISTS ix_memory_sources_pending_capture
    ON memory_sources(conversation_id, anchor_message_id)
    WHERE capture_status = 'pending_assistant';

COMMIT;
