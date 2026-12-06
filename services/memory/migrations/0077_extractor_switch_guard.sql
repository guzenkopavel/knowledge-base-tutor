-- A pinned extraction must not be stranded by an operator configuration edit.
-- New unpinned jobs can use the new selection after the application lock is released.
CREATE FUNCTION memory_guard_extractor_switch() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (OLD.config_revision IS DISTINCT FROM NEW.config_revision
      AND OLD.config->'profile_integration'='true'::jsonb
      AND OLD.config->'profile_evidence'->'enabled'='true'::jsonb
      AND OLD.config->'profile_extraction'->'enabled'='true'::jsonb
      AND NEW.config->'profile_integration'='true'::jsonb
      AND NEW.config->'profile_evidence'->'enabled'='true'::jsonb
      AND NEW.config->'profile_extraction'->'enabled'='true'::jsonb)
     OR COALESCE(OLD.config->'profile_extraction'->>'extractor','hindsight') IS DISTINCT FROM
        COALESCE(NEW.config->'profile_extraction'->>'extractor','hindsight') THEN
    IF EXISTS (SELECT FROM memory_profile_extraction_jobs j
               JOIN memory_engine_windows w USING(window_id)
               WHERE w.app_id=OLD.app_id AND (j.status IN ('extracting','delivering','retired')
                   OR j.status='ready' AND j.config_revision IS NOT NULL))
       OR EXISTS (SELECT FROM memory_profile_recovery_pending p
                  JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=OLD.app_id)
       OR EXISTS (SELECT FROM memory_profile_recovery_exclusions e
                  JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=OLD.app_id) THEN
      RAISE EXCEPTION 'profile extractor has unresolved jobs' USING ERRCODE='55000';
    END IF;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_extractor_switch_guard BEFORE UPDATE OF config,config_revision ON applications
FOR EACH ROW EXECUTE FUNCTION memory_guard_extractor_switch();
