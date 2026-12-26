-- Closing an admission ends outstanding playback authority. It does not
-- establish how much audio reached the learner.
ALTER TABLE learning_mastery_voice_outputs ADD COLUMN termination text
    CHECK (termination IN ('complete','interrupted','revoked'));

CREATE FUNCTION terminate_mastery_voice_outputs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.closed AND NOT OLD.closed THEN
        UPDATE learning_mastery_voice_outputs
           SET terminal=true, termination='revoked'
         WHERE call_id=NEW.call_id AND NOT terminal;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER terminate_mastery_voice_outputs_on_close
AFTER UPDATE OF closed ON learning_mastery_voice_grants
FOR EACH ROW EXECUTE FUNCTION terminate_mastery_voice_outputs();
