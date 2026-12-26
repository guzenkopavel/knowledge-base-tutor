CREATE TABLE learning_intents (
    id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
    version bigint NOT NULL CHECK(version>0),
    created timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE learning_intent_versions (
    intent text NOT NULL REFERENCES learning_intents(id),
    version bigint NOT NULL, input jsonb NOT NULL, fingerprint text NOT NULL,
    status text NOT NULL, messages jsonb NOT NULL DEFAULT '[]',
    PRIMARY KEY(intent,version)
);
CREATE TABLE learning_intent_jobs (
    id text PRIMARY KEY, intent text NOT NULL, version bigint NOT NULL,
    content text NOT NULL, status text NOT NULL DEFAULT 'queued',
    lease text, expires timestamptz, created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(intent,version) REFERENCES learning_intent_versions,
    UNIQUE(intent,version)
);
CREATE TABLE learning_intent_spend (
    intent text NOT NULL REFERENCES learning_intents(id),
    request text NOT NULL, version bigint NOT NULL, job text NOT NULL REFERENCES learning_intent_jobs(id),
    reserved bigint NOT NULL CHECK(reserved>0), used bigint CHECK(used>=0 AND used<=reserved),
    PRIMARY KEY(intent,request)
);
CREATE TABLE learning_intent_previews (
    preview text PRIMARY KEY REFERENCES learning_previews(id),
    intent text NOT NULL, version bigint NOT NULL,
    FOREIGN KEY(intent,version) REFERENCES learning_intent_versions,
    UNIQUE(intent,version)
);
ALTER TABLE learning_enrollments ADD COLUMN activated boolean NOT NULL DEFAULT true;
CREATE TABLE learning_intent_selections (
    id text PRIMARY KEY, intent text NOT NULL, version bigint NOT NULL,
    preview text NOT NULL REFERENCES learning_intent_previews(preview),
    digest text NOT NULL, teacher text NOT NULL, capabilities jsonb NOT NULL,
    enrollment text REFERENCES learning_enrollments(id), status text NOT NULL,
    created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(intent,version) REFERENCES learning_intent_versions
);
CREATE UNIQUE INDEX one_intent_claim ON learning_intent_selections(intent)
    WHERE status IN ('queued','preparing','unknown','active');
