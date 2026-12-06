-- A forgotten record also closes its supporting fragments in the record's
-- area. Other independently sourced records remain available.
CREATE TABLE memory_source_redactions (
    record_id text NOT NULL REFERENCES memory_records(record_id),
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    area text NOT NULL CHECK (area IN ('relation','scene')),
    scene_key text NOT NULL, branch text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (record_id,source_id),
    CHECK ((area='relation' AND scene_key='') OR (area='scene' AND scene_key<>''))
);
CREATE INDEX memory_source_redactions_lookup ON memory_source_redactions(source_id,area,scene_key,branch);
