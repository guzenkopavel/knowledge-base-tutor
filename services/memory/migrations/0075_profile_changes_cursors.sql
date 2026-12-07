CREATE TABLE memory_profile_changes_cursors (
  cursor_id text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL,
  user_id text NOT NULL, persona_id text NOT NULL, principal text NOT NULL,
  credential_digest bytea NOT NULL, session_id text NOT NULL REFERENCES memory_sessions(session_id),
  config_revision integer NOT NULL, version bigint NOT NULL, policy_epoch bigint NOT NULL,
  branch_rev integer NOT NULL, grant_fingerprint bytea NOT NULL, request_digest bytea NOT NULL,
  owner_request jsonb NOT NULL, owner_snapshot text NOT NULL, owner_version bigint NOT NULL,
  dictionary_version bigint NOT NULL, value_hash bytea NOT NULL, clock jsonb NOT NULL,
  expires_at timestamptz NOT NULL, after_version bigint NOT NULL, after_id text NOT NULL
);
CREATE INDEX memory_profile_changes_cursors_expiry ON memory_profile_changes_cursors(expires_at);
