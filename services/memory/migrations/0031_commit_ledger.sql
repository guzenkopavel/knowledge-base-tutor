-- Durable capture of PostgreSQL transaction commit times.  This ledger is not
-- yet used to select historical revisions; see T-005 before enabling it.
CREATE TABLE memory_commit_ledger (
    transaction_id xid8 PRIMARY KEY,
    staged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    committed_at timestamptz
);
