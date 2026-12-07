-- Reconciliation records only technical identities, never profile content.
CREATE TABLE memory_profile_intent_rebase_pending (
  window_id text PRIMARY KEY,
  ordinal integer NOT NULL,
  owner_key text NOT NULL,
  owner_version bigint NOT NULL,
  FOREIGN KEY (window_id, ordinal) REFERENCES memory_profile_extraction_items(window_id, ordinal)
);
CREATE TABLE memory_profile_intent_rebases (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  window_id text NOT NULL,
  ordinal integer NOT NULL,
  old_key text NOT NULL UNIQUE,
  old_version bigint NOT NULL,
  new_key text NOT NULL UNIQUE,
  new_version bigint NOT NULL CHECK (new_version > old_version),
  FOREIGN KEY (window_id, ordinal) REFERENCES memory_profile_extraction_items(window_id, ordinal)
);
-- Earlier versions left submitted intents in conflict. Fence them before any
-- retry; owner edits and erasure remain terminal under owner certification.
INSERT INTO memory_profile_intent_rebase_pending(window_id,ordinal,owner_key,owner_version)
SELECT j.window_id,i.ordinal,i.owner_key,i.owner_version
FROM memory_profile_extraction_jobs j
JOIN LATERAL (SELECT ordinal,owner_key,owner_version FROM memory_profile_extraction_items
  WHERE window_id=j.window_id AND receipt IS NULL AND NOT fenced ORDER BY ordinal LIMIT 1) i ON true
WHERE j.status='conflict';
UPDATE memory_profile_extraction_jobs j SET status='delivering',lease_id=NULL,lease_until=NULL,
  next_attempt=clock_timestamp()
WHERE status='conflict' AND EXISTS (SELECT 1 FROM memory_profile_intent_rebase_pending p WHERE p.window_id=j.window_id);
