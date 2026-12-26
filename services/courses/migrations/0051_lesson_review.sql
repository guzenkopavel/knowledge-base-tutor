-- A meeting boundary and its review jobs are independent of the live lesson.
CREATE TABLE learning_review_boundaries (
    meeting text PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments,
    generation bigint NOT NULL,
    edition text NOT NULL,
    closed_version bigint NOT NULL,
    pending_commands text[] NOT NULL DEFAULT '{}',
    created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE learning_review_jobs (
    id text PRIMARY KEY,
    meeting text NOT NULL REFERENCES learning_review_boundaries,
    submission text NOT NULL REFERENCES learning_submissions,
    input_digest text NOT NULL,
    input jsonb NOT NULL,
    status text NOT NULL DEFAULT 'queued'
      CHECK(status IN ('queued','processing','unknown','review','complete')),
    lease text, expires timestamptz, result jsonb,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(submission,input_digest)
);
CREATE INDEX learning_review_claim ON learning_review_jobs(status,expires,created);
CREATE TABLE learning_review_evidence (
    id text PRIMARY KEY,
    submission text NOT NULL REFERENCES learning_submissions,
    criterion text NOT NULL,
    evidence_digest text NOT NULL,
    evidence jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(submission,criterion,evidence_digest)
);
CREATE TRIGGER immutable_review_evidence BEFORE UPDATE OR DELETE ON learning_review_evidence
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TRIGGER immutable_review_boundary BEFORE UPDATE OR DELETE ON learning_review_boundaries
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
