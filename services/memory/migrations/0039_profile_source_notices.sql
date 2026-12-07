-- Separate consumer: do not mark the shared Memory outbox as delivered.
-- Notifications contain only opaque dependencies, never message or fact text.
CREATE TABLE memory_profile_source_notices (
    event_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    dependency_id text NOT NULL, source_revision integer NOT NULL, source_epoch integer NOT NULL,
    action text NOT NULL CHECK (action IN ('corrected','forgotten','rewound','access_changed')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts integer NOT NULL DEFAULT 0, lease_id uuid, lease_until timestamptz, delivered_at timestamptz
);
CREATE INDEX memory_profile_source_notices_pending ON memory_profile_source_notices
    (next_attempt,created_at,event_id) WHERE delivered_at IS NULL;

CREATE FUNCTION memory_notice_proofs(source text, notice_action text) RETURNS void LANGUAGE sql AS $$
  INSERT INTO memory_profile_source_notices
    (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
  SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
    source_revision,source_epoch,notice_action FROM memory_profile_proofs WHERE source_id=source
$$;

CREATE FUNCTION memory_notice_source_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.revoked_at IS DISTINCT FROM OLD.revoked_at AND NEW.revoked_at IS NOT NULL THEN
    PERFORM memory_notice_proofs(NEW.service_id,'forgotten');
  ELSIF NEW.current_rev IS DISTINCT FROM OLD.current_rev THEN
    PERFORM memory_notice_proofs(NEW.service_id,'corrected');
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_source AFTER UPDATE OF current_rev,revoked_at ON memory_event_sources
    FOR EACH ROW EXECUTE FUNCTION memory_notice_source_change();

CREATE FUNCTION memory_notice_redacted_source() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM memory_notice_proofs(NEW.source_id,'forgotten');
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_redaction AFTER INSERT ON memory_source_redactions
    FOR EACH ROW EXECUTE FUNCTION memory_notice_redacted_source();

CREATE FUNCTION memory_notice_policy_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.policy_epoch,NEW.read_enabled,NEW.write_enabled) IS DISTINCT FROM
     (OLD.policy_epoch,OLD.read_enabled,OLD.write_enabled) THEN
    INSERT INTO memory_profile_source_notices
      (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
    SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),p.app_id,p.tenant_id,p.user_id,p.dependency_id,
      p.source_revision,p.source_epoch,'access_changed' FROM memory_profile_proofs p
      JOIN memory_event_sources s ON s.service_id=p.source_id
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(NEW.app_id,NEW.tenant_id,NEW.user_id,NEW.persona_id);
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_policy AFTER UPDATE ON memory_pair_policies
    FOR EACH ROW EXECUTE FUNCTION memory_notice_policy_change();
