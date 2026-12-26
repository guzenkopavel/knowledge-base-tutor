-- Immutable provenance for the selected material and dictated parts of a work revision.
CREATE TABLE learning_presentation_work (
    attempt text NOT NULL,
    revision bigint NOT NULL,
    provenance jsonb NOT NULL,
    PRIMARY KEY (attempt, revision),
    FOREIGN KEY (attempt, revision) REFERENCES learning_work(attempt, revision)
);
