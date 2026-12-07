-- Add the structured explanation preference described by the interaction
-- matrix. Operator-published dictionaries remain under operator control.
CREATE FUNCTION profile_explanation_extension() RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
  SELECT '[{"field":"human.explanation","value_type":"string","allowed_values":["example"],"purpose":"preference","action_axis":"explanation","accept_hypothesis":false}]'::jsonb
$$;

CREATE OR REPLACE FUNCTION profile_seed_dictionary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO profile_dictionary_revisions(app_id,revision,fields,is_current)
  VALUES (NEW.app_id,1,'[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
     {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
     {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb || profile_default_extensions() || profile_explanation_extension(),true);
  RETURN NEW;
END $$;

WITH baseline AS MATERIALIZED (
 SELECT d.app_id,d.revision,d.fields,
        (SELECT max(prior.revision)+1 FROM profile_dictionary_revisions prior WHERE prior.app_id=d.app_id) AS next_revision
 FROM profile_dictionary_revisions d
 WHERE d.is_current AND d.revision IN (1,2) AND d.fields='[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
     {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
     {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb || profile_default_extensions()
), retired AS (
 UPDATE profile_dictionary_revisions d SET is_current=false FROM baseline b
 WHERE d.app_id=b.app_id AND d.revision=b.revision RETURNING d.app_id
)
INSERT INTO profile_dictionary_revisions(app_id,revision,fields,is_current)
SELECT b.app_id,b.next_revision,b.fields || profile_explanation_extension(),true
FROM baseline b JOIN retired r ON r.app_id=b.app_id;
