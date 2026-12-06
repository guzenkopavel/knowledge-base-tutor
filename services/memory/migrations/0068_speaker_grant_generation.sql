-- A deleted and re-created speaker grant is a new authorization, even when
-- all of its visible fields match the previous grant.
ALTER TABLE memory_speaker_grants ADD COLUMN grant_generation uuid NOT NULL DEFAULT gen_random_uuid();

CREATE FUNCTION memory_refresh_speaker_grant_generation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW IS DISTINCT FROM OLD THEN
    NEW.grant_generation := gen_random_uuid();
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_speaker_grant_generation_before_update
BEFORE UPDATE ON memory_speaker_grants
FOR EACH ROW EXECUTE FUNCTION memory_refresh_speaker_grant_generation();
