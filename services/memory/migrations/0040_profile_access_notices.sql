-- Changes to a destination grant can affect a shared profile whose proof was
-- issued in another persona's conversation. Invalidate all dependencies for
-- that subject; Memory remains authoritative when the profile is re-read.
CREATE FUNCTION memory_notice_subject_access(subject_app text, subject_tenant text, subject_user text)
RETURNS void LANGUAGE sql AS $$
  INSERT INTO memory_profile_source_notices
    (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
  SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
    source_revision,source_epoch,'access_changed' FROM memory_profile_proofs
    WHERE (app_id,tenant_id,user_id)=(subject_app,subject_tenant,subject_user)
$$;

CREATE FUNCTION memory_notice_scope_access() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM memory_notice_subject_access(OLD.app_id,OLD.tenant_id,OLD.user_id);
  IF TG_OP='UPDATE' AND (NEW.app_id,NEW.tenant_id,NEW.user_id) IS DISTINCT FROM
      (OLD.app_id,OLD.tenant_id,OLD.user_id) THEN
    PERFORM memory_notice_subject_access(NEW.app_id,NEW.tenant_id,NEW.user_id);
  END IF;
  RETURN OLD;
END $$;
CREATE TRIGGER memory_profile_notice_scope_delete AFTER DELETE ON memory_scope_grants
    FOR EACH ROW EXECUTE FUNCTION memory_notice_scope_access();
CREATE TRIGGER memory_profile_notice_scope_update AFTER UPDATE ON memory_scope_grants
    FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM NEW.*) EXECUTE FUNCTION memory_notice_scope_access();

CREATE FUNCTION memory_notice_speaker_access() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.role='user' AND OLD.speaker=OLD.user_id THEN
    PERFORM memory_notice_subject_access(OLD.app_id,OLD.tenant_id,OLD.user_id);
  END IF;
  IF TG_OP='UPDATE' AND NEW.role='user' AND NEW.speaker=NEW.user_id AND
     (OLD.role<>'user' OR OLD.speaker<>OLD.user_id OR
      (NEW.app_id,NEW.tenant_id,NEW.user_id) IS DISTINCT FROM (OLD.app_id,OLD.tenant_id,OLD.user_id)) THEN
    PERFORM memory_notice_subject_access(NEW.app_id,NEW.tenant_id,NEW.user_id);
  END IF;
  RETURN OLD;
END $$;
CREATE TRIGGER memory_profile_notice_speaker_delete AFTER DELETE ON memory_speaker_grants
    FOR EACH ROW EXECUTE FUNCTION memory_notice_speaker_access();
CREATE TRIGGER memory_profile_notice_speaker_update AFTER UPDATE ON memory_speaker_grants
    FOR EACH ROW WHEN (OLD.* IS DISTINCT FROM NEW.*) EXECUTE FUNCTION memory_notice_speaker_access();

CREATE FUNCTION memory_notice_profile_configuration() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.config->'profile_evidence' IS DISTINCT FROM OLD.config->'profile_evidence' THEN
    INSERT INTO memory_profile_source_notices
      (event_id,app_id,tenant_id,user_id,dependency_id,source_revision,source_epoch,action)
    SELECT 'evt' || replace(gen_random_uuid()::text,'-',''),app_id,tenant_id,user_id,dependency_id,
      source_revision,source_epoch,'access_changed' FROM memory_profile_proofs WHERE app_id=NEW.app_id;
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_profile_notice_configuration AFTER UPDATE OF config ON applications
    FOR EACH ROW EXECUTE FUNCTION memory_notice_profile_configuration();
