-- Course v2 enrollment using the existing course.v1 input-only transport.
-- No audio persists. A final utterance is a draft, never a submission.
CREATE TABLE learning_voice_grants (
    call_id text PRIMARY KEY,
    enrollment text NOT NULL, attempt text NOT NULL,
    FOREIGN KEY(enrollment,attempt) REFERENCES learning_attempts(enrollment,id),
    session_hash text NOT NULL REFERENCES sessions(session_hash) ON DELETE CASCADE,
    request_key text NOT NULL, ticket_hash text NOT NULL,
    generation bigint NOT NULL, version bigint NOT NULL,
    opened boolean NOT NULL DEFAULT false, closed boolean NOT NULL DEFAULT false,
    seq bigint NOT NULL DEFAULT 0, active_turn text, input_rev bigint NOT NULL DEFAULT 0,
    expires timestamptz NOT NULL DEFAULT now()+interval '60 seconds',
    UNIQUE(session_hash,request_key)
);
CREATE INDEX learning_live_calls ON learning_voice_grants(enrollment) WHERE NOT closed;
CREATE TABLE learning_voice_drafts (
    call_id text REFERENCES learning_voice_grants ON DELETE CASCADE,
    turn_id text, input_rev bigint NOT NULL, transcript text NOT NULL,
    uncertain boolean NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(call_id,turn_id)
);
