-- One private provider identity per enrollment generation. No native IDs leave Courses.
CREATE TABLE learning_mastery_bindings (
    id text PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments(id),
    generation bigint NOT NULL,
    account_revision bigint NOT NULL,
    topic jsonb NOT NULL,
    snapshot jsonb,
    public_state jsonb NOT NULL DEFAULT '{}',
    action_version bigint NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'pending',
    UNIQUE(enrollment,generation)
);
CREATE TABLE learning_mastery_commands (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    kind text NOT NULL CHECK(kind IN ('create','turn')),
    payload jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued'
      CHECK(status IN ('queued','sent','unknown','confirmed','rejected','review')),
    lease text, expires timestamptz,
    dispatched boolean NOT NULL DEFAULT false,
    created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX mastery_dispatch ON learning_mastery_commands(status,expires,created);
CREATE UNIQUE INDEX mastery_one_pending ON learning_mastery_commands(binding)
    WHERE status IN ('queued','sent','unknown');
CREATE TABLE learning_mastery_events (
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    event_id text NOT NULL, cursor bigint NOT NULL, type text NOT NULL, data jsonb NOT NULL,
    PRIMARY KEY(binding,event_id)
);
-- Delivery has its own sequence. It never changes the action version.
CREATE TABLE learning_mastery_delivery (
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    delivery_id text NOT NULL, sequence bigint NOT NULL,
    action_id text NOT NULL, kind text NOT NULL, fragment_id text,
    from_offset bigint, to_offset bigint, fingerprint text NOT NULL,
    PRIMARY KEY(binding,delivery_id,sequence)
);
