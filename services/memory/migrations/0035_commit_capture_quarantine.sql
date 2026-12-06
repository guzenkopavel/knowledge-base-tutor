-- A missing commit timestamp must not starve all later transactions.  The
-- unresolved row still has no publication time and cannot be read as history.
ALTER TABLE memory_commit_ledger ADD COLUMN capture_error text;
CREATE INDEX memory_commit_ledger_pending_capture_idx ON memory_commit_ledger (transaction_id)
  WHERE committed_at IS NULL AND capture_error IS NULL;
