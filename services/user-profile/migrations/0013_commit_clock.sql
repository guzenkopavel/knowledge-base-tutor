-- New revisions carry the transaction that made them visible. The exclusive
-- DDL lock makes the migration boundary a reliable upper bound for old rows.
ALTER TABLE user_profile_claim_revisions ADD COLUMN commit_transaction xid8;
CREATE TABLE user_profile_commit_boundary (migrated_at timestamptz NOT NULL);
INSERT INTO user_profile_commit_boundary VALUES (clock_timestamp());
CREATE TABLE user_profile_commit_ledger (
    transaction_id xid8 PRIMARY KEY,
    committed_at timestamptz,
    capture_error text
);
CREATE INDEX user_profile_commit_pending ON user_profile_commit_ledger(transaction_id)
    WHERE committed_at IS NULL AND capture_error IS NULL;

CREATE FUNCTION user_profile_stage_commit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_setting('track_commit_timestamp') <> 'on' THEN
    RAISE EXCEPTION 'commit timestamp tracking is required';
  END IF;
  NEW.commit_transaction := pg_current_xact_id();
  INSERT INTO user_profile_commit_ledger(transaction_id) VALUES (NEW.commit_transaction)
    ON CONFLICT (transaction_id) DO NOTHING;
  RETURN NEW;
END
$$;
CREATE TRIGGER user_profile_revision_commit BEFORE INSERT ON user_profile_claim_revisions
  FOR EACH ROW EXECUTE FUNCTION user_profile_stage_commit();

CREATE FUNCTION user_profile_known_by(transaction_id xid8, cutoff timestamptz) RETURNS boolean
LANGUAGE plpgsql STABLE AS $$
DECLARE
  committed timestamptz;
  current_xid numeric;
BEGIN
  IF transaction_id IS NULL THEN
    IF cutoff < (SELECT migrated_at FROM user_profile_commit_boundary) THEN
      RAISE EXCEPTION 'legacy publication time is unavailable';
    END IF;
    RETURN true;
  END IF;
  SELECT l.committed_at INTO committed FROM user_profile_commit_ledger l
    WHERE l.transaction_id=user_profile_known_by.transaction_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'publication ledger entry is unavailable';
  END IF;
  IF committed IS NULL THEN
    IF current_setting('track_commit_timestamp') <> 'on' THEN
      RAISE EXCEPTION 'commit timestamp tracking is unavailable';
    END IF;
    current_xid := pg_snapshot_xmax(pg_current_snapshot())::text::numeric;
    IF abs(current_xid - transaction_id::text::numeric) >= 2147483648 THEN
      RAISE EXCEPTION 'historical transaction is too old to resolve';
    END IF;
    committed := pg_xact_commit_timestamp(mod(transaction_id::text::numeric,4294967296)::text::xid);
    IF committed IS NULL THEN
      RAISE EXCEPTION 'historical transaction commit time is unavailable';
    END IF;
  END IF;
  RETURN committed <= cutoff;
END
$$;
