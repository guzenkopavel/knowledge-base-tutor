-- Explicit form sources share revocation and provenance with conversation sources,
-- but do not occupy a conversation sequence number.
ALTER TABLE memory_event_sources ALTER COLUMN seq DROP NOT NULL;
ALTER TABLE memory_event_sources ALTER COLUMN turn_id DROP NOT NULL;
ALTER TABLE memory_event_sources ADD COLUMN source_kind text NOT NULL DEFAULT 'event'
  CHECK (source_kind IN ('event','inline'));
ALTER TABLE memory_event_sources ADD CONSTRAINT memory_source_kind_shape CHECK (
  (source_kind='event' AND seq IS NOT NULL AND turn_id IS NOT NULL) OR
  (source_kind='inline' AND seq IS NULL AND turn_id IS NULL)
);

CREATE TABLE memory_records (
    record_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    scene_key text NOT NULL, branch text NOT NULL,
    area text NOT NULL CHECK (area IN ('relation','scene')),
    current_rev integer NOT NULL CHECK (current_rev > 0),
    initiative text NOT NULL DEFAULT 'allow' CHECK (initiative IN ('allow','deny')),
    revoked_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships (app_id,tenant_id,user_id,persona_id),
    CHECK ((area='relation' AND scene_key='') OR (area='scene' AND scene_key<>''))
);
CREATE INDEX memory_records_scope ON memory_records(app_id,tenant_id,user_id,persona_id,area,scene_key,branch);
CREATE TABLE memory_record_revisions (
    record_id text NOT NULL REFERENCES memory_records(record_id),
    rev integer NOT NULL CHECK (rev > 0),
    version integer NOT NULL CHECK (version > 0),
    fact jsonb NOT NULL,
    actor text NOT NULL,
    source_status text NOT NULL CHECK (source_status IN ('explicit','derived')),
    revised_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (record_id,rev)
);
CREATE TABLE memory_record_basis (
    record_id text NOT NULL, record_rev integer NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    PRIMARY KEY (record_id,record_rev,source_id,source_rev),
    FOREIGN KEY (record_id,record_rev) REFERENCES memory_record_revisions(record_id,rev)
);
CREATE INDEX memory_record_basis_source ON memory_record_basis(source_id);
CREATE TABLE memory_record_conditions (
    record_id text NOT NULL, record_rev integer NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    PRIMARY KEY (record_id,record_rev,source_id,source_rev),
    FOREIGN KEY (record_id,record_rev) REFERENCES memory_record_revisions(record_id,rev)
);
