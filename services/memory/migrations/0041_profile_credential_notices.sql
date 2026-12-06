-- Authentication and permissions of the verifier are also part of the
-- current authority. Treat changes as cache invalidations, not deletion.
CREATE FUNCTION memory_notice_credential_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF (NEW.principal,NEW.permissions,NEW.revoked_at,NEW.app_id) IS DISTINCT FROM
     (OLD.principal,OLD.permissions,OLD.revoked_at,OLD.app_id) THEN
    INSERT INTO memory_profile_source_notices
      (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
    SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
      source_revision,source_epoch,'access_changed' FROM memory_profile_proofs WHERE app_id=OLD.app_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_credential AFTER UPDATE ON credentials
    FOR EACH ROW EXECUTE FUNCTION memory_notice_credential_change();

CREATE FUNCTION memory_notice_credential_tenant_delete() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO memory_profile_source_notices
    (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
  SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
    source_revision,source_epoch,'access_changed' FROM memory_profile_proofs
    WHERE (app_id,tenant_id)=(OLD.app_id,OLD.tenant_id);
  RETURN OLD;
END $$;
CREATE TRIGGER memory_profile_notice_credential_tenant AFTER DELETE ON credential_tenants
    FOR EACH ROW EXECUTE FUNCTION memory_notice_credential_tenant_delete();
