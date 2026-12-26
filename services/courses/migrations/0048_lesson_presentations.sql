-- A presentation is pinned to one native command and, once verified, one question.
ALTER TABLE learning_mastery_guards ADD COLUMN lesson_tools boolean NOT NULL DEFAULT false;
CREATE TABLE learning_lesson_presentations (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    command text NOT NULL REFERENCES learning_mastery_commands(id),
    request_key text NOT NULL,
    fingerprint text NOT NULL,
    context_version text NOT NULL,
    goal text NOT NULL,
    criterion text NOT NULL,
    instance text NOT NULL REFERENCES learning_tool_instances(id),
    context jsonb NOT NULL,
    address jsonb NOT NULL,
    parts jsonb NOT NULL,
    revision bigint NOT NULL DEFAULT 1,
    control jsonb NOT NULL DEFAULT '{"parts":[],"address":{},"controller":"teacher"}',
    question_id text,
    action_id text,
    action_version bigint,
    UNIQUE(binding, command, request_key)
);
CREATE UNIQUE INDEX learning_lesson_presentation_question
    ON learning_lesson_presentations(binding, question_id) WHERE question_id IS NOT NULL;
CREATE TABLE learning_lesson_presentation_observations (
    presentation text NOT NULL REFERENCES learning_lesson_presentations(id),
    sequence bigint NOT NULL,
    fingerprint text NOT NULL,
    receipt jsonb NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(presentation, sequence)
);
CREATE TABLE learning_lesson_presentation_consents (
    id text PRIMARY KEY,
    binding text NOT NULL REFERENCES learning_mastery_bindings(id),
    action_id text NOT NULL,
    action_version bigint NOT NULL,
    account_revision bigint NOT NULL,
    source jsonb NOT NULL,
    decision text NOT NULL CHECK(decision IN ('accept','decline')),
    UNIQUE(binding, action_id, action_version, account_revision, source)
);
