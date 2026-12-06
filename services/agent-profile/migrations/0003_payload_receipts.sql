-- A content-free receipt verifies commit because Payload's transaction adapter
-- does not always propagate a PostgreSQL commit error to its caller.
CREATE TABLE agent_payload_commit_receipts (
    receipt_id uuid PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX agent_payload_receipts_created ON agent_payload_commit_receipts(created_at);
