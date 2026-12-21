-- Keep the old record and its delivery history as the authority for imported facts.
CREATE TABLE memory_story_legacy_links (
    story_id text PRIMARY KEY REFERENCES memory_stories(story_id) ON DELETE CASCADE,
    anchor_rev integer NOT NULL CHECK (anchor_rev > 0),
    record_id text UNIQUE NOT NULL REFERENCES memory_records(record_id) ON DELETE CASCADE,
    record_rev integer NOT NULL CHECK (record_rev > 0)
);

CREATE FUNCTION memory_link_legacy_stories() RETURNS bigint LANGUAGE sql AS $$
WITH plans AS MATERIALIZED (
    SELECT m.record_id, m.current_rev AS record_rev, s.service_id AS story_id,
           s.current_rev AS anchor_rev,
           substring(e.event->'data'->>'text' FROM '(?i)\m(собеседован[а-яё]*|интервью)\M') AS title,
           count(*) OVER (PARTITION BY s.service_id) AS choices
    FROM memory_records m
    JOIN memory_record_revisions r ON (r.record_id, r.rev) = (m.record_id, m.current_rev)
    JOIN memory_record_basis b ON (b.record_id, b.record_rev) = (m.record_id, m.current_rev)
    JOIN memory_event_sources s ON (s.service_id, s.current_rev) = (b.source_id, b.source_rev)
    JOIN memory_event_revisions e ON
        (e.app_id,e.tenant_id,e.user_id,e.persona_id,e.principal,e.scene_key,e.branch,e.source_id,e.source_rev)
        = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
    JOIN memory_sessions session ON session.session_id = s.session_id
    WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id,m.scene_key,m.branch)
          = (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch)
      AND m.area = 'relation' AND session.audience = 'private' AND s.scene_key = ''
      AND m.revoked_at IS NULL AND s.revoked_at IS NULL AND s.source_kind = 'event'
      AND r.source_status = 'explicit' AND r.fact->>'kind' = 'reported_plan' AND r.fact->>'field' = 'plan.interview'
      AND e.event->'meta'->>'role' = 'user' AND e.event->'meta'->>'speaker' = s.user_id
      AND e.event->'meta'->>'origin' = 'conversation' AND e.event->'data'->>'stage' = 'final_input'
      AND NOT EXISTS (
          SELECT 1 FROM memory_record_basis other
          WHERE (other.record_id,other.record_rev) = (b.record_id,b.record_rev)
            AND (other.source_id,other.source_rev) <> (b.source_id,b.source_rev)
      )
      AND NOT EXISTS (
          SELECT 1 FROM memory_record_conditions c
          WHERE (c.record_id,c.record_rev) = (b.record_id,b.record_rev)
      )
      AND NOT EXISTS (
          SELECT 1 FROM memory_source_redactions d WHERE d.source_id = s.service_id AND d.area = 'relation'
      )
), inserted AS (
    INSERT INTO memory_stories (story_id,anchor_rev,title)
    SELECT story_id,anchor_rev,title FROM plans WHERE choices = 1 AND title IS NOT NULL
    ON CONFLICT DO NOTHING
    RETURNING story_id
), linked AS (
    INSERT INTO memory_story_legacy_links (story_id,anchor_rev,record_id,record_rev)
    SELECT p.story_id,p.anchor_rev,p.record_id,p.record_rev FROM plans p
    WHERE p.choices = 1 AND p.title IS NOT NULL
      AND (EXISTS (SELECT 1 FROM inserted i WHERE i.story_id = p.story_id)
           OR EXISTS (SELECT 1 FROM memory_stories s
                      WHERE (s.story_id,s.anchor_rev) = (p.story_id,p.anchor_rev)))
    ON CONFLICT (story_id) DO UPDATE SET record_rev = EXCLUDED.record_rev
    WHERE (memory_story_legacy_links.record_id, memory_story_legacy_links.anchor_rev)
          = (EXCLUDED.record_id, EXCLUDED.anchor_rev)
      AND memory_story_legacy_links.record_rev < EXCLUDED.record_rev
    RETURNING story_id
)
SELECT count(*) FROM linked;
$$;

SELECT memory_link_legacy_stories();
