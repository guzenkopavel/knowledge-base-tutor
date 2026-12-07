-- A source is owned by its publisher and its authorized conversation scope.
-- Revisions retain their own event IDs while occupying one logical sequence.
CREATE TABLE memory_event_sources (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    principal text NOT NULL, scene_key text NOT NULL, branch text NOT NULL, source_id text NOT NULL,
    service_id text NOT NULL UNIQUE,
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    seq integer NOT NULL CHECK (seq > 0), turn_id text NOT NULL,
    current_rev integer NOT NULL CHECK (current_rev > 0),
    revoked_at timestamptz,
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id),
    UNIQUE (session_id,seq),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships (app_id,tenant_id,user_id,persona_id)
);
CREATE TABLE memory_event_revisions (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    principal text NOT NULL, scene_key text NOT NULL, branch text NOT NULL, source_id text NOT NULL,
    source_rev integer NOT NULL CHECK (source_rev > 0), event_id text NOT NULL,
    event jsonb NOT NULL, event_hash bytea NOT NULL CHECK (octet_length(event_hash)=32),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id,source_rev),
    UNIQUE (app_id,tenant_id,principal,event_id),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)
      REFERENCES memory_event_sources
        (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,source_id)
);
CREATE INDEX memory_event_revisions_recorded_at ON memory_event_revisions (app_id,tenant_id,user_id,recorded_at);
