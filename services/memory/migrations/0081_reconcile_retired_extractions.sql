-- Revisit old cleaned windows with uncertain deliveries. Recovery either
-- transfers the pinned baseline to a surviving manifest or fences every
-- outstanding owner intent even when no source survives.
UPDATE memory_engine_window_recovery q SET completed_at=NULL,next_attempt=clock_timestamp()
WHERE q.completed_at IS NOT NULL
  AND NOT EXISTS (SELECT FROM memory_profile_recovery_pending p WHERE p.origin_window_id=q.window_id)
  AND EXISTS (
  SELECT FROM memory_profile_extraction_jobs j
  JOIN memory_profile_extraction_items i USING(window_id)
  WHERE j.window_id=q.window_id AND j.status='retired'
    AND i.receipt IS NULL AND NOT i.fenced);

-- A retired extraction is settled only after cleanup and a consecutive
-- prefix of receipts followed exclusively by owner-confirmed fences.
CREATE OR REPLACE FUNCTION memory_guard_extractor_switch() RETURNS trigger LANGUAGE plpgsql AS $$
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
               WHERE w.app_id=OLD.app_id AND
                 (j.status IN ('extracting','delivering')
                  OR j.status='ready' AND j.config_revision IS NOT NULL
                  OR j.status='retired' AND NOT (
                    EXISTS (SELECT FROM memory_engine_window_runs r
                            JOIN memory_engine_window_recovery q USING(window_id)
                            WHERE r.window_id=j.window_id AND r.status IN ('cleaned','skipped')
                              AND q.completed_at IS NOT NULL)
                    AND (NOT EXISTS (SELECT FROM memory_profile_extraction_items i
                                     WHERE i.window_id=j.window_id)
                         OR (j.owner_version IS NOT NULL
                             AND NOT EXISTS (SELECT FROM memory_profile_extraction_items i
                               WHERE i.window_id=j.window_id AND
                                 (i.owner_version <> j.owner_version+i.ordinal
                                  OR (NOT i.fenced AND (i.receipt IS NULL OR
                                      i.receipt->'profile_version' IS DISTINCT FROM to_jsonb(i.owner_version+1)))
                                  OR (i.fenced AND i.receipt IS NOT NULL)
                                  OR (i.receipt IS NOT NULL AND EXISTS (
                                      SELECT FROM memory_profile_extraction_items prior
                                      WHERE prior.window_id=i.window_id AND prior.ordinal<i.ordinal AND prior.fenced))))
                             AND (SELECT count(*)=max(i.ordinal)+1
                                  FROM memory_profile_extraction_items i WHERE i.window_id=j.window_id))))))
       OR EXISTS (SELECT FROM memory_profile_recovery_pending p
                  JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=OLD.app_id)
       OR EXISTS (SELECT FROM memory_profile_recovery_exclusions e
                  JOIN memory_engine_windows w USING(window_id) WHERE w.app_id=OLD.app_id) THEN
      RAISE EXCEPTION 'profile extractor has unresolved jobs' USING ERRCODE='55000';
    END IF;
  END IF;
  RETURN NEW;
END $$;
