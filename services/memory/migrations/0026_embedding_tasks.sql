CREATE TABLE memory_embedding_tasks (
    job_id uuid NOT NULL REFERENCES memory_engine_jobs(job_id) ON DELETE CASCADE,
    model_revision text NOT NULL CHECK (length(model_revision) BETWEEN 1 AND 200),
    dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 3072),
    status text NOT NULL DEFAULT 'ready' CHECK (status IN ('ready','done','retired')),
    lease_id uuid, lease_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts integer NOT NULL DEFAULT 0,
    PRIMARY KEY (job_id,model_revision,dimensions)
);
CREATE INDEX memory_embedding_tasks_due ON memory_embedding_tasks(status,next_attempt,lease_until);
