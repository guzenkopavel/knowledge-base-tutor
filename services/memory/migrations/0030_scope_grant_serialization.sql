-- Serialize creation/movement of a grant with readers that fingerprint the
-- whole relationship. Row locks alone cannot lock grants that do not yet exist.
CREATE FUNCTION memory_serialize_scope_grant() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM 1 FROM memory_relationships
    WHERE (app_id,tenant_id,user_id,persona_id)=(NEW.app_id,NEW.tenant_id,NEW.user_id,NEW.persona_id)
    FOR UPDATE;
  IF TG_OP = 'UPDATE' AND NEW IS DISTINCT FROM OLD THEN
    NEW.grant_generation := gen_random_uuid();
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER memory_serialize_scope_grant_before_write
BEFORE INSERT OR UPDATE ON memory_scope_grants
FOR EACH ROW EXECUTE FUNCTION memory_serialize_scope_grant();
