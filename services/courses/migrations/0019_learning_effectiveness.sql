-- Permission concerns this exposure only. Decisions stay with their original submission.
CREATE TABLE learning_effect_consent (
    attempt text, placement text,
    account_revision bigint NOT NULL,
    allowed boolean NOT NULL,
    feedback text CHECK(feedback IN ('useful','difficult','declined')),
    PRIMARY KEY(attempt,placement),
    FOREIGN KEY(attempt,placement) REFERENCES learning_presentations,
    CHECK (allowed OR feedback IS NULL)
);
CREATE INDEX learning_outcomes_by_enrollment ON learning_attempts(enrollment,created);
