CREATE TABLE stopped_playbacks (
 call_id text REFERENCES call_grants ON DELETE CASCADE,
 playback_id text, PRIMARY KEY(call_id,playback_id)
);
ALTER TABLE lesson_messages ADD COLUMN memory_state text NOT NULL DEFAULT 'off';
