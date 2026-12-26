-- v2 owns its worker queue. A1 workers never claim these rows.
CREATE TABLE learning_enrollments (
    id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
    edition_id text NOT NULL, teacher text NOT NULL,
    generation bigint NOT NULL DEFAULT 1 CHECK(generation>0),
    version bigint NOT NULL DEFAULT 0,
    stage text NOT NULL, state jsonb NOT NULL,
    executor text NOT NULL DEFAULT 'native', frozen boolean NOT NULL DEFAULT false,
    FOREIGN KEY (app_id,tenant_id,subject_id) REFERENCES accounts
);
CREATE INDEX learning_owner ON learning_enrollments(app_id,tenant_id,subject_id);
CREATE TABLE learning_attempts (
    id text PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments,
    step text NOT NULL, variant text NOT NULL, variant_revision int NOT NULL,
    family text NOT NULL, mode text NOT NULL, subject_type text NOT NULL,
    evaluation_ref text NOT NULL, criteria jsonb NOT NULL,
    assistance jsonb NOT NULL DEFAULT '{}', context jsonb NOT NULL,
    work_revision bigint NOT NULL DEFAULT 0, closed boolean NOT NULL DEFAULT false,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(enrollment,id)
);
CREATE UNIQUE INDEX one_learning_attempt ON learning_attempts(enrollment) WHERE NOT closed;

CREATE TABLE learning_work (
    attempt text REFERENCES learning_attempts, revision bigint,
    parts jsonb NOT NULL, attachments jsonb NOT NULL,
    input text NOT NULL, confirmed boolean NOT NULL, edits text[] NOT NULL,
    created timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(attempt,revision)
);
CREATE TABLE learning_edits (
    id text PRIMARY KEY, attempt text NOT NULL, base bigint NOT NULL,
    part text NOT NULL, author text NOT NULL, proposal text NOT NULL,
    criteria text[] NOT NULL, shown timestamptz, disposition text,
    FOREIGN KEY(attempt,base) REFERENCES learning_work
);
CREATE TABLE learning_operations (
    id text PRIMARY KEY, app_id text NOT NULL,tenant_id text NOT NULL,subject_id text NOT NULL,
    key text NOT NULL, fingerprint text NOT NULL, receipt jsonb NOT NULL,
    UNIQUE(app_id,tenant_id,subject_id,key),
    FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);

CREATE TABLE learning_submissions (
    id text PRIMARY KEY, attempt text NOT NULL UNIQUE, work_revision bigint NOT NULL,
    operation text UNIQUE NOT NULL REFERENCES learning_operations,
    conditions jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(attempt,work_revision) REFERENCES learning_work
);
CREATE TABLE outbox_v2 (
    operation text PRIMARY KEY REFERENCES learning_operations,
    enrollment text NOT NULL REFERENCES learning_enrollments,
    command jsonb NOT NULL, account_revision bigint NOT NULL,
    lease text, expires timestamptz, dispatched boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'queued' CHECK(status IN ('queued','sent','unknown','confirmed','review','rejected')),
    created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX learning_dispatch ON outbox_v2(status,expires);
CREATE TABLE learning_evidence (
    operation text PRIMARY KEY REFERENCES learning_operations,
    detail jsonb NOT NULL, expires timestamptz NOT NULL DEFAULT now()+interval '7 days'
);

CREATE TABLE learning_observations (
    id text PRIMARY KEY, submission text NOT NULL REFERENCES learning_submissions,
    criterion text NOT NULL, revision int NOT NULL, observation jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(), UNIQUE(submission,criterion)
);
CREATE TABLE decision_revisions (
    observation text REFERENCES learning_observations, revision bigint,
    decision jsonb NOT NULL, status text NOT NULL, reason text NOT NULL,
    created timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(observation,revision)
);
CREATE TABLE learning_credits (
    observation text, revision bigint, enrollment text REFERENCES learning_enrollments,
    criterion text, stale boolean NOT NULL DEFAULT false,
    PRIMARY KEY(observation,revision,enrollment,criterion),
    FOREIGN KEY(observation,revision) REFERENCES decision_revisions
);
CREATE TABLE learning_events (
    seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments,
    version bigint NOT NULL, kind text NOT NULL, payload jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(), UNIQUE(enrollment,version)
);

CREATE TRIGGER immutable_learning_work BEFORE UPDATE OR DELETE ON learning_work
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TRIGGER immutable_submission BEFORE UPDATE OR DELETE ON learning_submissions
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TRIGGER immutable_observation BEFORE UPDATE OR DELETE ON learning_observations
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TRIGGER immutable_decision BEFORE UPDATE OR DELETE ON decision_revisions
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
