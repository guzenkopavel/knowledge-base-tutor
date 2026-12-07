CREATE TABLE memory_checkpoints (
    checkpoint_id text PRIMARY KEY,
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    branch_rev integer NOT NULL,
    policy_epoch integer NOT NULL,
    through_seq integer NOT NULL,
    summary jsonb NOT NULL,
    dependencies jsonb NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX memory_checkpoints_session ON memory_checkpoints (session_id, expires_at);
