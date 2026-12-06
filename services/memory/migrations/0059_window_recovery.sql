-- Rebuild only the surviving members of a retired window. The queue and
-- exclusion contain opaque identifiers, never source or generated text.
CREATE TABLE memory_engine_window_recovery (
  window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
  next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
  completed_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX memory_engine_window_recovery_due ON memory_engine_window_recovery(next_attempt)
  WHERE completed_at IS NULL;
CREATE TABLE memory_profile_recovery_exclusions (
  window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
-- Recover work retired before this migration as well as future retirements.
INSERT INTO memory_engine_window_recovery(window_id)
  SELECT window_id FROM memory_engine_window_runs WHERE status IN ('cleaned','skipped')
  ON CONFLICT DO NOTHING;
