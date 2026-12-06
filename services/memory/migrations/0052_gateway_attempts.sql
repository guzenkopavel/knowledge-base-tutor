-- A request is fenced before any upstream I/O. No request or response text is stored.
CREATE TABLE memory_gateway_attempts (
  app_id text NOT NULL,
  tenant_id text NOT NULL,
  principal text NOT NULL,
  session_id text NOT NULL,
  client_key text NOT NULL,
  request_hash bytea NOT NULL,
  request_id text NOT NULL UNIQUE,
  state text NOT NULL CHECK (state IN ('started', 'completed', 'failed')),
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (app_id, tenant_id, principal, session_id, client_key)
);
