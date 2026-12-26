-- Private, versioned lesson presentations and learner work. No playback creates an attempt.
CREATE TABLE learning_lesson_spaces (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    action_id text NOT NULL,
    resource_id text NOT NULL,
    resource_version text NOT NULL,
    revision bigint NOT NULL DEFAULT 1,
    state jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(binding,action_id,resource_id,resource_version)
);
CREATE TABLE learning_lesson_space_operations (
    space text NOT NULL REFERENCES learning_lesson_spaces(id),
    key text NOT NULL,
    fingerprint text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY(space,key)
);
CREATE TABLE learning_lesson_space_work (
    space text NOT NULL REFERENCES learning_lesson_spaces(id),
    revision bigint NOT NULL,
    content jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(space,revision)
);
CREATE TABLE learning_lesson_space_observations (
    space text NOT NULL REFERENCES learning_lesson_spaces(id),
    key text NOT NULL,
    revision bigint NOT NULL,
    receipt jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(space,key)
);
CREATE TABLE learning_lesson_space_submissions (
    space text NOT NULL REFERENCES learning_lesson_spaces(id),
    key text NOT NULL,
    work_revision bigint NOT NULL,
    receipt jsonb NOT NULL,
    PRIMARY KEY(space,key),
    FOREIGN KEY(space,work_revision) REFERENCES learning_lesson_space_work(space,revision)
);
