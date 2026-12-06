-- Count complete failed attempts, not ordinary polling or successful checks.
ALTER TABLE memory_engine_window_runs
  ADD COLUMN retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 7);
