-- A closed source stays closed even if the operator's advisory-lock session dies.
CREATE TABLE user_profile_transfer_gates (
    app_id text PRIMARY KEY REFERENCES applications(app_id),
    closed boolean NOT NULL DEFAULT false,
    epoch bigint NOT NULL DEFAULT 0 CHECK (epoch >= 0)
);
INSERT INTO user_profile_transfer_gates(app_id) SELECT app_id FROM applications;
CREATE FUNCTION user_profile_create_transfer_gate() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO user_profile_transfer_gates(app_id) VALUES (NEW.app_id);
  RETURN NEW;
END
$$;
CREATE TRIGGER user_profile_application_transfer_gate AFTER INSERT ON applications
  FOR EACH ROW EXECUTE FUNCTION user_profile_create_transfer_gate();
