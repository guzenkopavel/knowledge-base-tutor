CREATE TABLE learning_streams (
    app_id text,tenant_id text,subject_id text,subscription text NOT NULL,
    cursor bigint NOT NULL DEFAULT 0, PRIMARY KEY(app_id,tenant_id,subject_id,subscription),
    FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);
CREATE TABLE learning_received (
    app_id text,tenant_id text,subject_id text,subscription text,event_id text,sequence bigint NOT NULL,
    PRIMARY KEY(app_id,tenant_id,subject_id,subscription,event_id),
    UNIQUE(app_id,tenant_id,subject_id,subscription,sequence),
    FOREIGN KEY(app_id,tenant_id,subject_id,subscription) REFERENCES learning_streams
);
CREATE TABLE learning_dependencies (
    app_id text,tenant_id text,subject_id text,subscription text,
    target text, kind text CHECK(kind IN ('placement','evaluation','citation','analysis','bookmark','note')),
    ref jsonb NOT NULL, placement jsonb NOT NULL, stale boolean NOT NULL DEFAULT true,
    PRIMARY KEY(app_id,tenant_id,subject_id,subscription,target,kind,ref),
    FOREIGN KEY(app_id,tenant_id,subject_id,subscription) REFERENCES learning_streams
);
CREATE INDEX learning_dependents ON learning_dependencies(app_id,tenant_id,subject_id,(ref->>'collectionId'),(ref->>'objectId'),(ref->>'revision'));
