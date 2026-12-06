-- Earlier extractors could issue profile evidence from role-play scenes.
-- Keep their proof IDs as tombstones: the profile owner may already hold one.
ALTER TABLE memory_profile_proofs ADD COLUMN invalidated_at timestamptz;

-- A later explicit user command may supply the same fact and source. It must
-- receive a new proof, never revive the invalidated automatic proof.
DO $$
DECLARE constraint_name text;
BEGIN
  SELECT conname INTO STRICT constraint_name FROM pg_constraint
    WHERE conrelid='memory_profile_proofs'::regclass AND contype='u'
      AND array_length(conkey,1)=7;
  EXECUTE format('ALTER TABLE memory_profile_proofs DROP CONSTRAINT %I', constraint_name);
END $$;
CREATE UNIQUE INDEX memory_profile_proofs_active_identity ON memory_profile_proofs
  (app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
  WHERE invalidated_at IS NULL;

WITH extracted AS (
  SELECT proof_id FROM memory_profile_extraction_items
  UNION SELECT proof_id FROM memory_profile_extraction_item_bases
), invalidated AS (
  UPDATE memory_profile_proofs p SET invalidated_at=clock_timestamp()
  FROM extracted e, memory_event_sources s
  WHERE p.proof_id=e.proof_id AND s.service_id=p.source_id AND s.scene_key<>''
    AND p.invalidated_at IS NULL
  RETURNING p.app_id,p.tenant_id,p.user_id,p.dependency_id,p.source_revision,p.source_epoch
)
INSERT INTO memory_profile_source_notices
  (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
       source_revision,source_epoch,'access_changed' FROM invalidated;
