CREATE TABLE learning_personal_editions (
    id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
    base text NOT NULL, manifest jsonb NOT NULL, compiled jsonb NOT NULL,
    outline jsonb NOT NULL, digest text NOT NULL
);
CREATE TABLE learning_outcome_changes (
    id text PRIMARY KEY,
    enrollment text NOT NULL REFERENCES learning_enrollments(id),
    generation bigint NOT NULL, base_edition text NOT NULL,
    version bigint NOT NULL DEFAULT 1, digest text NOT NULL,
    request jsonb NOT NULL, comparison jsonb NOT NULL, candidate jsonb NOT NULL,
    status text NOT NULL DEFAULT 'proposed', candidate_enrollment text REFERENCES learning_enrollments(id),
    created timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX one_outcome_decision ON learning_outcome_changes(enrollment)
    WHERE status IN ('accepted','pending','unknown');
