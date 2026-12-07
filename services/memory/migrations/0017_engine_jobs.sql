-- The outbox has multiple consumers. Engine progress never marks the shared
-- message delivered for another consumer.
CREATE TABLE memory_engine_outbox_seen (
    outbox_id text PRIMARY KEY REFERENCES memory_outbox(outbox_id),
    seen_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE memory_engine_jobs (
    job_id uuid PRIMARY KEY,
    outbox_id text NOT NULL UNIQUE REFERENCES memory_outbox(outbox_id),
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    bank_id text NOT NULL, document_id text NOT NULL,
    status text NOT NULL DEFAULT 'ready'
      CHECK (status IN ('ready','submitting','polling','published','cleanup','cleaned','skipped')),
    policy_epoch integer,
    lease_id uuid, lease_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (source_id,source_rev), UNIQUE (bank_id,document_id),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships(app_id,tenant_id,user_id,persona_id)
);
CREATE INDEX memory_engine_jobs_ready ON memory_engine_jobs(status,next_attempt,lease_until);
