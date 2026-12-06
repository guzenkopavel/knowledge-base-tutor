-- The queue stores source coordinates and technical receipts, never copied text.
CREATE TABLE memory_profile_extraction_jobs (
    window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
    status text NOT NULL DEFAULT 'ready' CHECK (status IN
      ('ready','extracting','delivering','done','retired','conflict')),
    config_revision bigint, snapshot_bank text, owner_version bigint, dictionary_revision bigint,
    lease_id uuid, lease_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX memory_profile_extraction_jobs_ready ON memory_profile_extraction_jobs(status,next_attempt,lease_until);

CREATE TABLE memory_profile_extraction_items (
    window_id text NOT NULL REFERENCES memory_profile_extraction_jobs(window_id),
    ordinal integer NOT NULL CHECK (ordinal >= 0),
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_revision integer NOT NULL CHECK (source_revision > 0),
    field text NOT NULL, start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    proof_id text NOT NULL REFERENCES memory_profile_proofs(proof_id),
    owner_key text NOT NULL UNIQUE,
    owner_version bigint NOT NULL CHECK (owner_version >= 0),
    receipt jsonb,
    PRIMARY KEY (window_id,ordinal), UNIQUE (window_id,proof_id)
);
