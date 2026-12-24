-- A completed review can legitimately leave a dispute unresolved. Replaying its
-- delivery must not sample another model decision against the very same evidence.
CREATE TABLE memory_window_review_receipts (
    window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id) ON DELETE CASCADE,
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
INSERT INTO memory_window_review_receipts (window_id)
    SELECT window_id FROM memory_profile_extraction_jobs WHERE status = 'done';
