-- Durable receipts for teacher and learner commands on a pinned presentation.
CREATE TABLE learning_lesson_control_commands (
    presentation text NOT NULL REFERENCES learning_lesson_presentations(id),
    key text NOT NULL,
    fingerprint text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (presentation, key)
);
