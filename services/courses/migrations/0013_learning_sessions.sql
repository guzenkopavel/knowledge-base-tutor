CREATE TABLE learning_method_blocks (
    app_id text, tenant_id text, method text, revision bigint,
    reason text NOT NULL, PRIMARY KEY(app_id,tenant_id,method,revision)
);
CREATE TABLE learning_presentations (
    attempt text REFERENCES learning_attempts, placement text,
    teacher text NOT NULL, method jsonb NOT NULL, resource jsonb NOT NULL,
    family text NOT NULL, assistance text[] NOT NULL, shown timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(attempt,placement)
);
CREATE INDEX seen_family ON learning_presentations(family);
CREATE TABLE learning_execution_receipts (
    operation text PRIMARY KEY REFERENCES outbox_v2, result jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now()
);
