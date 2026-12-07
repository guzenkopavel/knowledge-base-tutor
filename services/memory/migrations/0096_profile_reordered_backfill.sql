-- Extend the historical repair to messages with the same reordered words.
-- Earlier automatic proofs may have been issued before predecessor tracking.
-- Bind possible exact-text predecessors conservatively. Subject versions are
-- serialized under the subject lock; when an old barrier is unavailable,
-- preserve the possible dependency instead of inventing an ordering.
INSERT INTO memory_profile_proof_predecessors(proof_id,source_id,source_revision)
SELECT DISTINCT p.proof_id,older.service_id,r.source_rev
FROM memory_profile_proofs p
JOIN memory_event_sources current ON current.service_id=p.source_id
JOIN memory_sessions cs ON cs.session_id=current.session_id
JOIN memory_event_revisions nr ON
  (nr.app_id,nr.tenant_id,nr.user_id,nr.persona_id,nr.principal,nr.scene_key,nr.branch,nr.source_id,nr.source_rev)=
  (current.app_id,current.tenant_id,current.user_id,current.persona_id,current.principal,current.scene_key,current.branch,current.source_id,p.source_revision)
LEFT JOIN memory_source_versions nv ON (nv.source_id,nv.source_rev)=(current.service_id,p.source_revision)
JOIN memory_event_sources older ON
  (older.app_id,older.tenant_id,older.user_id,older.persona_id,older.principal,older.scene_key,older.branch)=
  (current.app_id,current.tenant_id,current.user_id,current.persona_id,current.principal,current.scene_key,current.branch)
  AND older.service_id<>current.service_id
JOIN memory_sessions os ON os.session_id=older.session_id AND (os.channel,os.audience)=(cs.channel,cs.audience)
JOIN memory_event_revisions r ON
  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)=
  (older.app_id,older.tenant_id,older.user_id,older.persona_id,older.principal,older.scene_key,older.branch,older.source_id)
LEFT JOIN memory_source_versions ov ON (ov.source_id,ov.source_rev)=(older.service_id,r.source_rev)
WHERE p.invalidated_at IS NULL
  AND (EXISTS (SELECT 1 FROM memory_profile_extraction_items i WHERE i.proof_id=p.proof_id)
    OR EXISTS (SELECT 1 FROM memory_profile_extraction_item_bases b WHERE b.proof_id=p.proof_id))
  AND (ov.version IS NULL OR nv.version IS NULL OR ov.version<nv.version)
  AND r.event#>>'{meta,role}'='user' AND r.event#>>'{meta,speaker}'=older.user_id
  AND r.event#>>'{meta,origin}'='conversation' AND r.event#>>'{data,kind}'='message'
  AND r.event#>>'{data,stage}'='final_input'
  AND memory_profile_utterance_words(r.event#>>'{data,text}')=
      memory_profile_utterance_words(COALESCE(nr.event#>>'{data,text}',nr.event#>>'{inline,text}'))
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
  WHERE (s.revoked_at IS NOT NULL OR s.current_rev<>a.source_revision
    OR EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id))
    AND NOT EXISTS (SELECT 1 FROM memory_profile_source_notices n
      WHERE n.dependency_id=p.dependency_id AND n.action='forgotten')
) v;
