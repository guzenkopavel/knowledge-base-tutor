-- Preserve the start of each cleanup across retries. Legacy in-flight rows
-- have no provable start time and deliberately remain NULL.
ALTER TABLE memory_engine_jobs ADD COLUMN cleanup_started_at timestamptz;
ALTER TABLE memory_engine_jobs ADD COLUMN cleanup_completed_at timestamptz;
ALTER TABLE memory_engine_window_runs ADD COLUMN cleanup_started_at timestamptz;
ALTER TABLE memory_engine_window_runs ADD COLUMN cleanup_completed_at timestamptz;

CREATE FUNCTION memory_track_cleanup_time() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.status IN ('cleanup','retiring') AND OLD.status NOT IN ('cleanup','retiring') THEN
    NEW.cleanup_started_at := clock_timestamp();
    NEW.cleanup_completed_at := NULL;
  ELSIF NEW.status IN ('cleaned','ready') AND OLD.status IN ('cleanup','retiring') THEN
    IF NEW.cleanup_started_at IS NOT NULL THEN
      NEW.cleanup_completed_at := clock_timestamp();
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER memory_engine_jobs_cleanup_time BEFORE UPDATE OF status ON memory_engine_jobs
  FOR EACH ROW EXECUTE FUNCTION memory_track_cleanup_time();
CREATE TRIGGER memory_engine_windows_cleanup_time BEFORE UPDATE OF status ON memory_engine_window_runs
  FOR EACH ROW EXECUTE FUNCTION memory_track_cleanup_time();
