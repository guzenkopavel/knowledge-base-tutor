-- The time a revocation is committed, not the time its row was staged,
-- determines whether a subsequent utterance is genuinely new input.
-- Historical notices lack a reliable transaction identity and remain unknown;
-- they must never be used to infer that a later utterance followed deletion.
ALTER TABLE memory_profile_source_notices ADD COLUMN commit_transaction xid8;
CREATE TRIGGER memory_profile_notice_commit BEFORE INSERT ON memory_profile_source_notices
  FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();
