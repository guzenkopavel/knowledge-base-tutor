-- Extend the default dictionary without changing published revisions or overriding
-- an operator's custom dictionary. Existing baseline applications get revision 2.
CREATE FUNCTION profile_default_extensions() RETURNS jsonb LANGUAGE sql IMMUTABLE AS $$
  SELECT '[{"field":"human.life_stage","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.role","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.project","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.goal","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.goal_stage","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.value","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.response_pace","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.question_count","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.accessibility","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.feedback_style","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.support_mode","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.current_state","value_type":"string","allowed_values":[],"purpose":"observation","action_axis":null,"accept_hypothesis":false},{"field":"human.work_context","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.boundary","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.initiative","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},{"field":"human.episode","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.commitment","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.relationship","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},{"field":"human.personality_observation","value_type":"string","allowed_values":[],"purpose":"observation","action_axis":null,"accept_hypothesis":false}]'::jsonb
$$;

CREATE OR REPLACE FUNCTION profile_seed_dictionary() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO profile_dictionary_revisions(app_id, revision, fields, is_current)
  VALUES (NEW.app_id, 1, '[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
     {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
     {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb || profile_default_extensions(), true);
  RETURN NEW;
END $$;

WITH baseline AS MATERIALIZED (
  SELECT app_id, fields FROM profile_dictionary_revisions
  WHERE revision=1 AND is_current AND NOT EXISTS (
    SELECT 1 FROM profile_dictionary_revisions later WHERE later.app_id=profile_dictionary_revisions.app_id AND later.revision=2
  ) AND fields = '[{"field":"music.instrument","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.name","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.language","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":"language","accept_hypothesis":false},
     {"field":"human.profession","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.expertise","value_type":"string","allowed_values":[],"purpose":"fact","action_axis":null,"accept_hypothesis":false},
     {"field":"human.interest","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_criterion","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.explanation_format","value_type":"string","allowed_values":[],"purpose":"preference","action_axis":null,"accept_hypothesis":false},
     {"field":"human.choice_format","value_type":"string","allowed_values":["risks_first"],"purpose":"preference","action_axis":"choice_format","accept_hypothesis":false},
     {"field":"human.length","value_type":"string","allowed_values":["compact","detailed"],"purpose":"preference","action_axis":"length","accept_hypothesis":false}]'::jsonb
), retired AS (
  UPDATE profile_dictionary_revisions d SET is_current=false
  FROM baseline b WHERE d.app_id=b.app_id AND d.revision=1
  RETURNING d.app_id
)
INSERT INTO profile_dictionary_revisions(app_id,revision,fields,is_current)
SELECT b.app_id, 2, b.fields || profile_default_extensions(), true
FROM baseline b JOIN retired r ON r.app_id=b.app_id
WHERE NOT EXISTS (SELECT 1 FROM profile_dictionary_revisions x WHERE x.app_id=b.app_id AND x.revision=2);
