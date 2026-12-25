CREATE TABLE learning_transfers (
    id text PRIMARY KEY, enrollment text NOT NULL REFERENCES learning_enrollments,
    request_key text NOT NULL, fingerprint text NOT NULL, source text NOT NULL, target text NOT NULL,
    generation bigint NOT NULL, version bigint NOT NULL, boundary bigint NOT NULL,
    rollback_of text REFERENCES learning_transfers,
    state text NOT NULL CHECK(state IN ('prepared','switched','cancelled','rejected','paused')),
    report jsonb NOT NULL, created timestamptz NOT NULL DEFAULT clock_timestamp(),
    finished timestamptz, retries integer NOT NULL DEFAULT 0,
    UNIQUE(enrollment,request_key)
);
CREATE UNIQUE INDEX one_transfer_per_enrollment ON learning_transfers(enrollment)
    WHERE state IN ('prepared','paused');
-- Independent adapter state. Its local identifiers do not replace Courses IDs.
CREATE TABLE learning_executor_bindings (
    local_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    transfer text UNIQUE NOT NULL REFERENCES learning_transfers,
    snapshot jsonb NOT NULL, initial_digest text NOT NULL
);
CREATE TABLE learning_executor_results (
    binding uuid REFERENCES learning_executor_bindings ON DELETE CASCADE,
    local_id uuid PRIMARY KEY DEFAULT gen_random_uuid(), operation text NOT NULL,
    request_digest text NOT NULL, result jsonb NOT NULL, UNIQUE(binding,operation)
);
ALTER TABLE learning_enrollments ADD COLUMN executor_binding uuid REFERENCES learning_executor_bindings;
