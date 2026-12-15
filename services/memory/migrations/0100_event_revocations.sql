-- The immutable session FK pins app, tenant, pair, channel, audience and branch.
-- Retain the fence even after an idempotency receipt is garbage collected.
CREATE TABLE memory_event_revocations (
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    principal text NOT NULL,
    source_id text NOT NULL,
    PRIMARY KEY (session_id, principal, source_id)
);

-- Also protect a writer still running the previous application during rollout.
-- Both the writer and the revoker lock this session before touching its events.
CREATE FUNCTION memory_reject_revoked_event() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM memory_event_revocations
               WHERE (session_id, principal, source_id) =
                     (NEW.session_id, NEW.principal, NEW.source_id)) THEN
        RAISE EXCEPTION 'event revoked' USING ERRCODE = 'PVR01';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER memory_check_event_revocation BEFORE INSERT ON memory_event_sources
    FOR EACH ROW WHEN (NEW.source_kind = 'event') EXECUTE FUNCTION memory_reject_revoked_event();
