-- Legacy revisions predate commit timestamps. Keep their uncertainty boundary
-- with the application so a transfer cannot alter a neighbouring app's past.
ALTER TABLE user_profile_transfer_gates ADD COLUMN legacy_boundary timestamptz;
UPDATE user_profile_transfer_gates SET legacy_boundary=(SELECT migrated_at FROM user_profile_commit_boundary);
ALTER TABLE user_profile_transfer_gates ALTER COLUMN legacy_boundary SET NOT NULL;

CREATE OR REPLACE FUNCTION user_profile_create_transfer_gate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO user_profile_transfer_gates(app_id,legacy_boundary)
    VALUES (NEW.app_id,(SELECT migrated_at FROM user_profile_commit_boundary));
  RETURN NEW;
END
$$;

CREATE FUNCTION user_profile_known_by_app(transaction_id xid8, cutoff timestamptz, owner_app text)
RETURNS boolean LANGUAGE plpgsql STABLE AS $$
DECLARE boundary_time timestamptz;
BEGIN
  IF transaction_id IS NOT NULL THEN
    RETURN user_profile_known_by(transaction_id, cutoff);
  END IF;
  SELECT legacy_boundary INTO boundary_time FROM user_profile_transfer_gates WHERE app_id=owner_app;
  IF NOT FOUND OR boundary_time IS NULL THEN
    RAISE EXCEPTION 'legacy publication boundary is unavailable';
  END IF;
  IF cutoff < boundary_time THEN
    RAISE EXCEPTION 'legacy publication time is unavailable';
  END IF;
  RETURN true;
END
$$;
