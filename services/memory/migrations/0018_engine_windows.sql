-- A window is a manifest, never a copy of the source text. Its members are
-- immutable so that a retry has exactly the same provenance.
CREATE TABLE memory_engine_windows (
    window_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    bank_id text NOT NULL,
    policy_epoch integer NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships(app_id,tenant_id,user_id,persona_id)
);
CREATE TABLE memory_engine_window_members (
    window_id text NOT NULL REFERENCES memory_engine_windows(window_id),
    job_id uuid NOT NULL REFERENCES memory_engine_jobs(job_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    PRIMARY KEY (window_id,job_id)
);
