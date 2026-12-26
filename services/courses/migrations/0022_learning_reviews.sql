-- The public work remains immutable. This table stores a proposal, not a grade.
CREATE TABLE learning_appeals (
    observation text,
    revision bigint,
    request text NOT NULL,
    reviewer text,
    reviewer_revision bigint,
    proposal jsonb,
    confirmed_at timestamptz,
    PRIMARY KEY(observation,revision),
    FOREIGN KEY(observation,revision) REFERENCES decision_revisions
);
CREATE TABLE learning_portfolio (
    submission text PRIMARY KEY REFERENCES learning_submissions,
    included boolean NOT NULL,
    changed timestamptz NOT NULL DEFAULT now()
);
