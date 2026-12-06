-- Link new immutable revisions and checkpoints to the transaction that made
-- them visible. Existing rows have no reliable commit time and remain NULL.
ALTER TABLE memory_event_revisions ADD COLUMN commit_transaction xid8;
ALTER TABLE memory_record_revisions ADD COLUMN commit_transaction xid8;
ALTER TABLE memory_checkpoints ADD COLUMN commit_transaction xid8;

CREATE FUNCTION memory_stage_commit_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.commit_transaction := pg_current_xact_id();
  INSERT INTO memory_commit_ledger (transaction_id) VALUES (NEW.commit_transaction)
    ON CONFLICT (transaction_id) DO NOTHING;
  RETURN NEW;
END
$$;

CREATE TRIGGER memory_event_revision_commit BEFORE INSERT ON memory_event_revisions
  FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();
CREATE TRIGGER memory_record_revision_commit BEFORE INSERT ON memory_record_revisions
  FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();
CREATE TRIGGER memory_checkpoint_commit BEFORE INSERT ON memory_checkpoints
  FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();
