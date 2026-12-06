-- Each application owns immutable dictionary revisions.  Snapshots can keep
-- referring to an older revision after a new revision is made current.
CREATE TABLE profile_dictionary_revisions (
    app_id text NOT NULL REFERENCES applications(app_id),
    revision integer NOT NULL CHECK (revision > 0),
    fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'array' AND jsonb_array_length(fields) <= 200),
    is_current boolean NOT NULL DEFAULT false,
    PRIMARY KEY (app_id, revision)
);
CREATE UNIQUE INDEX profile_dictionary_one_current ON profile_dictionary_revisions(app_id) WHERE is_current;

CREATE FUNCTION profile_dictionary_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'DELETE' OR NEW.app_id IS DISTINCT FROM OLD.app_id OR NEW.revision IS DISTINCT FROM OLD.revision
     OR NEW.fields IS DISTINCT FROM OLD.fields THEN
    RAISE EXCEPTION 'published dictionary revision is immutable';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER profile_dictionary_immutable_revision
BEFORE UPDATE OR DELETE ON profile_dictionary_revisions FOR EACH ROW EXECUTE FUNCTION profile_dictionary_immutable();

CREATE FUNCTION profile_seed_dictionary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO profile_dictionary_revisions(app_id, revision, fields, is_current) VALUES (NEW.app_id, 1,
   '[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
     {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
     {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb, true);
  RETURN NEW;
END $$;

CREATE TRIGGER profile_seed_dictionary_on_application
AFTER INSERT ON applications FOR EACH ROW EXECUTE FUNCTION profile_seed_dictionary();

-- Registrations may precede this migration.
INSERT INTO profile_dictionary_revisions(app_id, revision, fields, is_current)
SELECT app_id, 1,
 '[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
   {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
   {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
   {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
   {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
   {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
   {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
   {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
   {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
   {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb, true
FROM applications;
