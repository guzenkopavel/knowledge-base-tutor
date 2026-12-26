-- Immutable lesson compositions. Closed verification data never enters the public projection.
CREATE TABLE learning_tool_instances (
    id text PRIMARY KEY,
    owner text NOT NULL,
    enrollment text NOT NULL REFERENCES learning_enrollments(id),
    generation bigint NOT NULL,
    edition text NOT NULL,
    task text NOT NULL,
    criterion text NOT NULL,
    fingerprint text NOT NULL,
    semantic text NOT NULL,
    source_ref jsonb NOT NULL,
    proposal jsonb NOT NULL,
    public_data jsonb NOT NULL,
    verification jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX learning_tool_semantics ON learning_tool_instances(owner,criterion,semantic);
CREATE TABLE learning_tool_variants (
    id text PRIMARY KEY,
    owner text NOT NULL,
    base_ref jsonb NOT NULL,
    template text NOT NULL,
    data jsonb NOT NULL,
    fingerprint text NOT NULL,
    created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE learning_tool_operations (
    owner text NOT NULL,
    key text NOT NULL,
    fingerprint text NOT NULL,
    instance text NOT NULL REFERENCES learning_tool_instances(id),
    PRIMARY KEY(owner,key)
);
CREATE TABLE learning_tool_deliveries (
    instance text NOT NULL REFERENCES learning_tool_instances(id),
    key text NOT NULL,
    fingerprint text NOT NULL,
    receipt jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(instance,key)
);
CREATE TABLE learning_tool_publications (
    id text NOT NULL,
    revision bigint NOT NULL,
    owner text NOT NULL,
    source_ref jsonb NOT NULL,
    proposal jsonb NOT NULL,
    fingerprint text NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(id,revision)
);
