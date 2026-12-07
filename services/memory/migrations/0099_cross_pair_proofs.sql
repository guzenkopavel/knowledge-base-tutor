-- Proofs created before cross-pair comparison lack fact-specific assessments. Attach
-- every possible earlier source unless a recorded assessment establishes
-- independence. This can suppress unrelated historical facts after erasure;
-- a fresh independently admitted source can establish them again. Never send
-- already revoked source text to a model to reconstruct this information.
INSERT INTO memory_profile_proof_predecessors(proof_id,source_id,source_revision)
SELECT DISTINCT p.proof_id,older.service_id,r.source_rev
FROM memory_profile_proofs p
JOIN memory_event_sources current ON current.service_id=p.source_id
JOIN memory_event_revisions nr ON
  (nr.app_id,nr.tenant_id,nr.user_id,nr.persona_id,nr.principal,nr.scene_key,nr.branch,nr.source_id,nr.source_rev)=
  (current.app_id,current.tenant_id,current.user_id,current.persona_id,current.principal,current.scene_key,current.branch,current.source_id,p.source_revision)
LEFT JOIN memory_source_versions nv ON (nv.source_id,nv.source_rev)=(current.service_id,p.source_revision)
JOIN memory_event_sources older ON
  (older.app_id,older.tenant_id,older.user_id,older.scene_key)=
  (current.app_id,current.tenant_id,current.user_id,current.scene_key)
  AND older.service_id<>current.service_id
JOIN memory_sessions os ON os.session_id=older.session_id
JOIN memory_event_revisions r ON
  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)=
  (older.app_id,older.tenant_id,older.user_id,older.persona_id,older.principal,older.scene_key,older.branch,older.source_id)
LEFT JOIN memory_source_versions ov ON (ov.source_id,ov.source_rev)=(older.service_id,r.source_rev)
WHERE p.invalidated_at IS NULL
  -- A group source that is currently forbidden and was never admitted to
  -- profile extraction cannot become a basis merely because it existed.
  -- Preserve previously admitted group sources even after policy changes.
  AND (os.audience<>'group'
    OR EXISTS (SELECT 1 FROM applications a WHERE a.app_id=older.app_id
      AND a.config->'profile_evidence'->'allow_group_source'='true'::jsonb)
    OR EXISTS (SELECT 1 FROM memory_profile_window_admissions admission
      WHERE (admission.source_id,admission.source_rev)=(older.service_id,r.source_rev)))
  AND (EXISTS (SELECT 1 FROM memory_profile_extraction_items i WHERE i.proof_id=p.proof_id)
    OR EXISTS (SELECT 1 FROM memory_profile_extraction_item_bases b WHERE b.proof_id=p.proof_id))
  AND (ov.version IS NULL OR nv.version IS NULL OR ov.version<nv.version)
  -- A user statement after an earlier source was already revoked is new
  -- input; do not recreate a dependency that the live extractor excludes.
  AND NOT EXISTS (SELECT 1 FROM memory_profile_source_lifecycle lifecycle
    WHERE (lifecycle.source_id,lifecycle.source_revision)=(older.service_id,r.source_rev)
      AND memory_knowledge_time(lifecycle.commit_transaction)<memory_knowledge_time(nr.commit_transaction))
  AND r.event#>>'{meta,role}'='user' AND r.event#>>'{meta,speaker}'=older.user_id
  AND r.event#>>'{meta,origin}'='conversation' AND r.event#>>'{data,kind}'='message'
  AND r.event#>>'{data,stage}'='final_input'
  AND NOT EXISTS (SELECT 1 FROM memory_profile_independence_reviews review
    WHERE (review.later_source_id,review.later_revision,review.earlier_source_id,review.earlier_revision,review.fact_hash)=
      (current.service_id,p.source_revision,older.service_id,r.source_rev,p.value_hash))
ON CONFLICT DO NOTHING;

-- A predecessor could already have been forgotten before this migration.
-- Notify the owner so old snapshots and derived projections are invalidated.
INSERT INTO memory_profile_source_notices
  (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),v.app_id,v.tenant_id,v.user_id,
  v.dependency_id,v.source_revision,v.source_epoch,'forgotten'
FROM (
  SELECT DISTINCT p.app_id,p.tenant_id,p.user_id,p.dependency_id,p.source_revision,p.source_epoch
  FROM memory_profile_proofs p JOIN memory_profile_proof_predecessors a USING(proof_id)
  JOIN memory_event_sources s ON s.service_id=a.source_id
  WHERE s.revoked_at IS NOT NULL OR s.current_rev<>a.source_revision
    OR EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id)
) v;
