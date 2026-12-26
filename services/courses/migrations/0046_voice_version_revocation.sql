-- Previously closed grants may still have unfinished output rows.
UPDATE learning_mastery_voice_outputs o SET terminal=true, termination='revoked'
FROM learning_mastery_voice_grants g
WHERE o.call_id=g.call_id AND g.closed AND NOT o.terminal;

CREATE FUNCTION revoke_stale_mastery_voice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE learning_mastery_voice_grants SET closed=true, active_turn=NULL
    WHERE target_kind='mastery' AND target_id=NEW.enrollment AND NOT closed
      AND ((scope->>'generation')::bigint <> NEW.generation
           OR (scope->>'version')::bigint <> NEW.action_version);
    RETURN NEW;
END;
$$;
CREATE TRIGGER revoke_stale_mastery_voice_on_version
AFTER UPDATE OF action_version, generation ON learning_mastery_bindings
FOR EACH ROW EXECUTE FUNCTION revoke_stale_mastery_voice();

CREATE FUNCTION revoke_stale_intent_voice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE learning_mastery_voice_grants SET closed=true, active_turn=NULL
    WHERE target_kind='intent' AND target_id=NEW.id AND NOT closed
      AND (scope->>'version')::bigint <> NEW.version;
    RETURN NEW;
END;
$$;
CREATE TRIGGER revoke_stale_intent_voice_on_version
AFTER UPDATE OF version ON learning_intents
FOR EACH ROW EXECUTE FUNCTION revoke_stale_intent_voice();
