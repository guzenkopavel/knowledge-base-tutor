-- Extraction can process windows out of order. A proof made from a verbatim
-- repeat remains dependent on earlier admitted source revisions.
CREATE TABLE memory_profile_proof_predecessors (
    proof_id text NOT NULL REFERENCES memory_profile_proofs(proof_id),
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_revision integer NOT NULL CHECK (source_revision > 0),
    PRIMARY KEY (proof_id,source_id,source_revision)
);
CREATE INDEX memory_profile_proof_predecessors_source
    ON memory_profile_proof_predecessors(source_id,source_revision);

CREATE FUNCTION memory_notice_predecessor() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE source text; notice_action text;
BEGIN
  IF TG_TABLE_NAME='memory_source_redactions' THEN
    source := NEW.source_id; notice_action := 'forgotten';
  ELSE
    source := NEW.service_id;
    IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at AND NEW.revoked_at IS NOT NULL THEN
      notice_action := 'forgotten';
    ELSIF NEW.current_rev IS DISTINCT FROM OLD.current_rev THEN
      notice_action := 'corrected';
    ELSE
      RETURN NEW;
    END IF;
  END IF;
  INSERT INTO memory_profile_source_notices
    (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
  SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),p.app_id,p.tenant_id,p.user_id,
    p.dependency_id,p.source_revision,p.source_epoch,notice_action
  FROM memory_profile_proofs p JOIN memory_profile_proof_predecessors a USING(proof_id)
  WHERE a.source_id=source;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_predecessor_source
  AFTER UPDATE OF current_rev,revoked_at ON memory_event_sources
  FOR EACH ROW EXECUTE FUNCTION memory_notice_predecessor();
CREATE TRIGGER memory_profile_notice_predecessor_redaction
  AFTER INSERT ON memory_source_redactions
  FOR EACH ROW EXECUTE FUNCTION memory_notice_predecessor();
