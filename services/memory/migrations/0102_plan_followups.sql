CREATE TABLE memory_plan_followups (
    record_id text PRIMARY KEY REFERENCES memory_records(record_id) ON DELETE CASCADE,
    record_rev integer NOT NULL CHECK (record_rev > 0),
    attempt_id text NOT NULL UNIQUE,
    session_id text NOT NULL,
    turn_id text NOT NULL,
    state text NOT NULL CHECK (state IN ('held', 'issued', 'delivered')),
    expires_at timestamptz NOT NULL,
    UNIQUE (session_id, turn_id)
);
