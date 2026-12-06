-- A vector is a derived index, never an authority for source content.
CREATE TABLE memory_source_embeddings (
    job_id uuid NOT NULL REFERENCES memory_engine_jobs(job_id) ON DELETE CASCADE,
    model_revision text NOT NULL CHECK (length(model_revision) BETWEEN 1 AND 200),
    dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 3072),
    embedding vector NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (job_id, model_revision, dimensions),
    CHECK (vector_dims(embedding) = dimensions)
);
CREATE INDEX memory_source_embeddings_model ON memory_source_embeddings(model_revision, dimensions);
