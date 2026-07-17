UPDATE daily_signals
SET app_usage = COALESCE((
    SELECT jsonb_agg(item - 'category')
    FROM jsonb_array_elements(COALESCE(app_usage, '[]'::jsonb)) AS item
), '[]'::jsonb);

ALTER TABLE daily_signals
DROP COLUMN IF EXISTS app_category_minutes;
