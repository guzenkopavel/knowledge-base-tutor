ALTER TABLE learning_previews ADD COLUMN compiled jsonb;
ALTER TABLE learning_previews ADD COLUMN request jsonb;

CREATE TABLE learning_notes (
    id text PRIMARY KEY, enrollment text NOT NULL REFERENCES learning_enrollments,
    placement text NOT NULL, ref jsonb NOT NULL, position integer NOT NULL,
    kind text NOT NULL, own_text text NOT NULL, created timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX notes_by_course ON learning_notes(enrollment,placement);
