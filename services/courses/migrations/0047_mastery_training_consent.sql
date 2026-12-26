-- Consent is scoped to one action. It does not record a presentation.
CREATE TABLE learning_mastery_training_consent (
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    action_version bigint NOT NULL,
    action_id text NOT NULL,
    attempt text NOT NULL REFERENCES learning_attempts(id),
    account_revision bigint NOT NULL,
    decision text NOT NULL CHECK (decision IN ('accept', 'decline')),
    PRIMARY KEY (binding, action_version, action_id)
);
