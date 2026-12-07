CREATE TABLE memory_record_cursors (
    cursor_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    version integer NOT NULL, policy_epoch integer NOT NULL, branch_rev integer NOT NULL,
    after_record_id text NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT (clock_timestamp() + interval '1 hour')
);
