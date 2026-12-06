-- Retain only the already-pinned owner version and dictionary for a recovered
-- manifest. No source or model text is duplicated here.
CREATE TABLE memory_profile_recovery_baselines (
  window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
  origin_window_id text NOT NULL REFERENCES memory_engine_windows(window_id),
  owner_version bigint NOT NULL CHECK (owner_version >= 0),
  dictionary_revision bigint NOT NULL CHECK (dictionary_revision > 0),
  config_revision bigint NOT NULL CHECK (config_revision > 0),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
