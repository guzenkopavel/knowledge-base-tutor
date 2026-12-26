-- Executor handoff stages are separate from programme revisions.
ALTER TABLE learning_mastery_bindings ADD COLUMN provider text NOT NULL DEFAULT 'deeptutor'
    CHECK(provider IN ('deeptutor','portable'));
ALTER TABLE learning_mastery_bindings ADD COLUMN public_namespace text;
CREATE TABLE learning_mastery_transfers (
    id text PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments,
    source_binding text NOT NULL REFERENCES learning_mastery_bindings,
    target_binding text NOT NULL REFERENCES learning_mastery_bindings,
    account_revision bigint NOT NULL,
    request_key text NOT NULL,
    fingerprint text NOT NULL,
    rollback_of text REFERENCES learning_mastery_transfers,
    boundary_version bigint NOT NULL,
    state text NOT NULL CHECK(state IN ('frozen','prepared','paused','switched','cancelled')),
    revision bigint NOT NULL DEFAULT 1,
    snapshot jsonb,
    checksum text,
    report jsonb NOT NULL DEFAULT '{}',
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(enrollment,request_key)
);
CREATE UNIQUE INDEX one_mastery_transfer ON learning_mastery_transfers(enrollment)
    WHERE state IN ('frozen','prepared','paused');
CREATE TABLE learning_mastery_transfer_actions (
    transfer text NOT NULL REFERENCES learning_mastery_transfers,
    request_key text NOT NULL,
    fingerprint text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY(transfer,request_key)
);
