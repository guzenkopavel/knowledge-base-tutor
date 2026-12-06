-- An isolated engine bank per immutable window.  No source or generated text
-- is persisted in this queue.  The retain ID is allocated before any HTTP.
CREATE TABLE memory_engine_window_runs (
    window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
    snapshot_bank text NOT NULL UNIQUE,
    retain_operation uuid NOT NULL UNIQUE,
    consolidation_operation text,
    summary_operation text,
    retry_after_cleanup boolean NOT NULL DEFAULT false,
    status text NOT NULL DEFAULT 'ready'
      CHECK (status IN ('ready','submitting','polling','retained','consolidation_submitting',
        'consolidation_polling','consolidated','summary_submitting','summary_polling','summarized',
        'cleanup','cleaned','skipped')),
    lease_id uuid, lease_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX memory_engine_window_runs_ready ON memory_engine_window_runs(status,next_attempt,lease_until);
CREATE TABLE memory_engine_window_schedule (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    bank_id text NOT NULL,
    next_scan timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id,bank_id),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships(app_id,tenant_id,user_id,persona_id)
);
