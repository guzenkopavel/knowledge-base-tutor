-- A source revision can only inherit a version obtained before its commit.
-- Absence is deliberately distinct from version zero and never backfilled.
CREATE TABLE memory_source_profile_baselines (
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    config_revision bigint NOT NULL CHECK (config_revision >= 0),
    owner_version bigint NOT NULL CHECK (owner_version >= 0),
    PRIMARY KEY (source_id, source_rev)
);
