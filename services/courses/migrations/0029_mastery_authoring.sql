CREATE TABLE learning_authoring_blocks (
    preview text NOT NULL REFERENCES learning_previews(id),
    block text NOT NULL,
    topic jsonb NOT NULL,
    grants jsonb NOT NULL,
    identity text,
    token_limit bigint NOT NULL CHECK(token_limit>0),
    status text NOT NULL,
    reason text NOT NULL,
    result jsonb,
    PRIMARY KEY(preview,block)
);
CREATE TABLE learning_authoring_jobs (
    id text PRIMARY KEY,
    preview text NOT NULL,
    block text NOT NULL,
    status text NOT NULL,
    lease text,
    expires timestamptz,
    created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(preview,block) REFERENCES learning_authoring_blocks
);
CREATE UNIQUE INDEX authoring_one_pending ON learning_authoring_jobs(preview,block)
    WHERE status IN ('queued','sent','unknown');
CREATE TABLE learning_authoring_spend (
    preview text NOT NULL,
    block text NOT NULL,
    request text NOT NULL,
    job text NOT NULL REFERENCES learning_authoring_jobs(id),
    reserved bigint NOT NULL CHECK(reserved>0),
    used bigint CHECK(used>=0 AND used<=reserved),
    PRIMARY KEY(preview,block,request),
    FOREIGN KEY(preview,block) REFERENCES learning_authoring_blocks
);
