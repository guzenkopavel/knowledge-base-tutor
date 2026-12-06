CREATE TABLE memory_changes_cursors (
    cursor_id text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL,
    user_id text NOT NULL, persona_id text NOT NULL, principal text NOT NULL,
    credential_digest bytea NOT NULL, session_id text NOT NULL REFERENCES memory_sessions(session_id),
    config_revision integer NOT NULL, version integer NOT NULL, policy_epoch integer NOT NULL,
    branch_rev integer NOT NULL, grant_fingerprint bytea NOT NULL, request_digest bytea NOT NULL,
    as_of timestamptz NOT NULL, expires_at timestamptz NOT NULL,
    after_version integer NOT NULL, after_record_id text NOT NULL,
    CHECK (expires_at > as_of)
);
CREATE INDEX memory_changes_cursors_expiry ON memory_changes_cursors(expires_at);
