-- A source is closed locally before Profile is notified. Keep the original
-- event IDs and receipt indefinitely so a lost owner response can be retried
-- without forgetting the source a second time or inventing new events.
CREATE TABLE memory_profile_source_forget_intents (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
    session_id text NOT NULL REFERENCES memory_sessions(session_id), client_key text NOT NULL,
    command_hash bytea NOT NULL CHECK (octet_length(command_hash)=32),
    user_id text NOT NULL, persona_id text NOT NULL, source_id text NOT NULL,
    notice_ids text[] NOT NULL, receipt jsonb NOT NULL, owner_verified boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,principal,session_id,client_key)
);
