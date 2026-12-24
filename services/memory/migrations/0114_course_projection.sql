-- Rebuildable metadata only. Authorization always joins the live sources.
CREATE TABLE memory_course_cursors (
    contact text PRIMARY KEY, through_version bigint NOT NULL DEFAULT 0
);
CREATE TABLE memory_course_candidates (
    contact text NOT NULL REFERENCES memory_course_cursors(contact) ON DELETE CASCADE,
    bucket text NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    revision integer NOT NULL,
    version bigint NOT NULL,
    document text NOT NULL,
    PRIMARY KEY (contact, source_id, bucket)
);
CREATE INDEX memory_course_recent ON memory_course_candidates (contact, bucket, version DESC);
CREATE INDEX memory_course_documents ON memory_course_candidates (contact, document);

-- Legacy pending rejections have no proof for a replay. Leave them for review.
ALTER TABLE memory_window_supersessions ADD COLUMN peer_window text;
ALTER TABLE memory_window_supersessions ADD COLUMN evidence_hash text;

ALTER TABLE memory_context_packets ADD COLUMN course_evidence boolean NOT NULL DEFAULT false;
