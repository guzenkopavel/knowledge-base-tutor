-- Reject writes before they commit if their historical publication time
-- cannot subsequently be determined. PostgreSQL requires a restart to change
-- track_commit_timestamp, so this remains stable for the transaction.
CREATE OR REPLACE FUNCTION memory_stage_commit_transaction() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('track_commit_timestamp') <> 'on' THEN
    RAISE EXCEPTION 'commit timestamp tracking is required';
  END IF;
  NEW.commit_transaction := pg_current_xact_id();
  INSERT INTO memory_commit_ledger (transaction_id) VALUES (NEW.commit_transaction)
    ON CONFLICT (transaction_id) DO NOTHING;
  RETURN NEW;
END
$$;
