-- Older servers accepted a delivery whose turn differed from its target.
-- Quarantine that event and its derivatives without deleting the original
-- generated message or an independently valid delivery.
CREATE TEMPORARY TABLE invalid_delivery_sources ON COMMIT DROP AS
WITH RECURSIVE invalid(id) AS (
  SELECT s.service_id
  FROM memory_event_sources s
  JOIN memory_event_revisions r ON
    (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
    = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
  LEFT JOIN memory_event_sources target ON target.service_id=r.event->'data'->'target'->>'id'
  WHERE s.source_kind='event' AND s.revoked_at IS NULL AND r.event->'data'->>'kind'='delivery'
    AND (target.service_id IS NULL OR target.session_id<>s.session_id OR target.turn_id<>s.turn_id)
  UNION
  SELECT d.derived_id FROM memory_source_dependencies d JOIN invalid i ON d.basis_id=i.id
)
SELECT s.service_id,s.app_id,s.tenant_id,s.user_id,s.persona_id
FROM memory_event_sources s JOIN invalid i ON i.id=s.service_id WHERE s.revoked_at IS NULL;

UPDATE memory_event_sources s SET revoked_at=clock_timestamp()
FROM invalid_delivery_sources bad WHERE s.service_id=bad.service_id;

DELETE FROM memory_source_embeddings e USING memory_engine_jobs j,invalid_delivery_sources bad
WHERE e.job_id=j.job_id AND j.source_id=bad.service_id;

-- One monotone barrier invalidates packets and pages for each affected user.
UPDATE memory_subject_versions v SET version=v.version+1
WHERE EXISTS (SELECT 1 FROM invalid_delivery_sources bad
  WHERE (bad.app_id,bad.tenant_id,bad.user_id)=(v.app_id,v.tenant_id,v.user_id));

INSERT INTO memory_outbox(outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
SELECT 'out' || replace(gen_random_uuid()::text,'-',''),bad.app_id,bad.tenant_id,bad.user_id,bad.persona_id,
       v.version,'source.revoked',jsonb_build_object('source_id',bad.service_id)
FROM invalid_delivery_sources bad JOIN memory_subject_versions v USING(app_id,tenant_id,user_id);
