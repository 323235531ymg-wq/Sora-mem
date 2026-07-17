BEGIN;

ALTER TABLE daily_signals
    ADD COLUMN IF NOT EXISTS app_usage jsonb NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS weather jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS clothing_guide text,
    ADD COLUMN IF NOT EXISTS weather_updated_at timestamptz,
    ADD COLUMN IF NOT EXISTS clothing_guide_generated_at timestamptz,
    ADD COLUMN IF NOT EXISTS collected_at timestamptz,
    ADD COLUMN IF NOT EXISTS device_timezone varchar(64);

DROP TABLE IF EXISTS user_stats;

COMMIT;
