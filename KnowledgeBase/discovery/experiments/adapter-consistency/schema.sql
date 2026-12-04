CREATE TABLE IF NOT EXISTS pilot_scopes (
    scope text PRIMARY KEY,
    version bigint NOT NULL DEFAULT 0,
    policy_epoch bigint NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS pilot_sources (
    scope text NOT NULL REFERENCES pilot_scopes,
    record_id text NOT NULL,
    record_rev integer NOT NULL,
    source_id text NOT NULL,
    source_rev integer NOT NULL,
    document_id text NOT NULL UNIQUE,
    text_value text,
    PRIMARY KEY (scope, record_id, record_rev),
    UNIQUE (scope, source_id, source_rev)
);
CREATE UNIQUE INDEX IF NOT EXISTS pilot_one_live_revision
    ON pilot_sources (scope, record_id) WHERE text_value IS NOT NULL;
CREATE TABLE IF NOT EXISTS pilot_commands (
    scope text NOT NULL REFERENCES pilot_scopes, key text NOT NULL, digest text NOT NULL,
    receipt jsonb NOT NULL, PRIMARY KEY (scope, key)
);
CREATE TABLE IF NOT EXISTS pilot_summaries (
    scope text NOT NULL REFERENCES pilot_scopes, version bigint NOT NULL,
    bank_id text NOT NULL, PRIMARY KEY (scope, version)
);
CREATE TABLE IF NOT EXISTS pilot_retains (
    job_id text PRIMARY KEY, scope text NOT NULL REFERENCES pilot_scopes,
    document_id text NOT NULL REFERENCES pilot_sources(document_id),
    published boolean
);
CREATE TABLE IF NOT EXISTS pilot_cleanup (
    document_id text PRIMARY KEY REFERENCES pilot_sources(document_id)
);
