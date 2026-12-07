-- Capture source lifecycle changes independently of whether any profile proof
-- has already been issued. A repeat can be processed before its original,
-- so proof-triggered notifications alone do not preserve its causal history.
-- Do not backfill from staged wall-clock values: old transitions have an
-- unknown order and require conservative handling by consumers.
CREATE TABLE memory_profile_source_lifecycle (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_revision integer NOT NULL CHECK (source_revision > 0),
    action text NOT NULL CHECK (action IN ('forgotten','corrected','redacted')),
    commit_transaction xid8
);
CREATE INDEX memory_profile_source_lifecycle_source
    ON memory_profile_source_lifecycle(source_id,source_revision,action);
CREATE TRIGGER memory_profile_source_lifecycle_commit
    BEFORE INSERT ON memory_profile_source_lifecycle
    FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();

CREATE FUNCTION memory_profile_record_source_lifecycle() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at AND NEW.revoked_at IS NOT NULL THEN
    INSERT INTO memory_profile_source_lifecycle(source_id,source_revision,action)
      VALUES (NEW.service_id,OLD.current_rev,'forgotten');
  ELSIF NEW.current_rev IS DISTINCT FROM OLD.current_rev THEN
    INSERT INTO memory_profile_source_lifecycle(source_id,source_revision,action)
      VALUES (NEW.service_id,OLD.current_rev,'corrected');
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_source_lifecycle_update
    AFTER UPDATE OF current_rev,revoked_at ON memory_event_sources
    FOR EACH ROW EXECUTE FUNCTION memory_profile_record_source_lifecycle();

CREATE FUNCTION memory_profile_record_source_redaction() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO memory_profile_source_lifecycle(source_id,source_revision,action)
    SELECT service_id,current_rev,'redacted' FROM memory_event_sources WHERE service_id=NEW.source_id;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_source_lifecycle_redaction
    AFTER INSERT ON memory_source_redactions
    FOR EACH ROW EXECUTE FUNCTION memory_profile_record_source_redaction();
