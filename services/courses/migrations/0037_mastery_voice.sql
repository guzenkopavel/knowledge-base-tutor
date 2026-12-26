-- Private, version-bound Voice admissions for intent and Mastery.
CREATE TABLE learning_mastery_voice_grants (
    call_id text PRIMARY KEY,
    target_kind text NOT NULL CHECK (target_kind IN ('intent','mastery')),
    target_id text NOT NULL,
    session_hash text NOT NULL,
    request_key text NOT NULL,
    fingerprint text NOT NULL,
    scope jsonb NOT NULL,
    scope_rev text NOT NULL,
    opened boolean NOT NULL DEFAULT false,
    closed boolean NOT NULL DEFAULT false,
    seq bigint NOT NULL DEFAULT 0,
    active_turn text,
    input_rev bigint NOT NULL DEFAULT 0,
    expires timestamptz NOT NULL DEFAULT now() + interval '60 seconds',
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(session_hash,request_key)
);
CREATE UNIQUE INDEX one_mastery_voice_grant ON learning_mastery_voice_grants(target_kind,target_id)
    WHERE NOT closed;
CREATE TABLE learning_mastery_voice_events (
    call_id text NOT NULL REFERENCES learning_mastery_voice_grants(call_id),
    seq bigint NOT NULL,
    fingerprint text NOT NULL,
    PRIMARY KEY(call_id,seq)
);
CREATE TABLE learning_mastery_voice_drafts (
    id text PRIMARY KEY,
    call_id text NOT NULL REFERENCES learning_mastery_voice_grants(call_id),
    turn_id text NOT NULL,
    input_rev bigint NOT NULL,
    transcript text NOT NULL,
    uncertain boolean NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(call_id,turn_id)
);
CREATE TABLE learning_mastery_voice_outputs (
    call_id text NOT NULL REFERENCES learning_mastery_voice_grants(call_id),
    request_id text NOT NULL,
    playback_id text NOT NULL,
    delivery_id text NOT NULL,
    content_rev text NOT NULL,
    last_seq bigint NOT NULL DEFAULT 0,
    segment bigint NOT NULL DEFAULT 0,
    played bigint NOT NULL DEFAULT 0,
    total_samples bigint,
    span_start bigint NOT NULL DEFAULT 0,
    span_end bigint NOT NULL DEFAULT 0,
    terminal boolean NOT NULL DEFAULT false,
    PRIMARY KEY(call_id,request_id)
);
