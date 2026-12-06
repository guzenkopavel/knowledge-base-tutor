-- Preserve the subject barrier independently of delivery or outbox retention.
CREATE TABLE memory_source_versions (
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    version integer NOT NULL CHECK (version > 0),
    PRIMARY KEY (source_id, source_rev)
);
CREATE INDEX memory_source_versions_order ON memory_source_versions(version, source_id);

INSERT INTO memory_source_versions (source_id, source_rev, version)
SELECT DISTINCT ON (s.service_id, r.source_rev) s.service_id, r.source_rev, o.version
FROM memory_event_sources s
JOIN memory_event_revisions r ON
  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id)
  = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id)
JOIN memory_outbox o ON (o.app_id,o.tenant_id,o.user_id,o.persona_id) =
  (s.app_id,s.tenant_id,s.user_id,s.persona_id)
  AND o.kind IN ('source.created','source.revised') AND o.payload->>'source_id'=s.service_id
  AND o.payload->>'rev'=r.source_rev::text
ORDER BY s.service_id, r.source_rev, o.version;

-- Without a committed barrier, ordering a live message or its delivery would
-- silently omit it from changes. Stop the upgrade until an authoritative
-- outbox is restored rather than inventing a version from timestamps.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM memory_event_sources s
    JOIN memory_event_revisions r ON
      (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
      = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
    LEFT JOIN memory_source_versions v ON (v.source_id,v.source_rev)=(s.service_id,r.source_rev)
    WHERE s.revoked_at IS NULL AND r.event->'data'->>'kind' IN ('message','delivery')
      AND v.source_id IS NULL
  ) THEN
    RAISE EXCEPTION 'Cannot reconstruct source versions: restore the authoritative Memory outbox before migrating';
  END IF;
END $$;

-- Old positions do not have a source/record type discriminator.
DELETE FROM memory_changes_cursors;
