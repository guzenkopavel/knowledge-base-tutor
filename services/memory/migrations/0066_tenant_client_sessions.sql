-- Existing sessions retain their service IDs and receipts; only the scope of
-- the client-supplied identifier changes.
ALTER TABLE memory_sessions DROP CONSTRAINT memory_sessions_app_id_client_session_key;
ALTER TABLE memory_sessions ADD CONSTRAINT memory_sessions_app_tenant_client_session_key
    UNIQUE (app_id,tenant_id,client_session);
