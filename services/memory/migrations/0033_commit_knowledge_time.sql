-- Fail closed if exact publication time cannot be established.  Pre-0032
-- rows deliberately have no transaction identity and need explicit recovery.
CREATE FUNCTION memory_knowledge_time(transaction_id xid8) RETURNS timestamptz
LANGUAGE plpgsql STABLE AS $$
DECLARE
  result timestamptz;
  current_xid numeric;
BEGIN
  IF transaction_id IS NULL THEN
    RAISE EXCEPTION 'historical publication time is unavailable';
  END IF;
  SELECT l.committed_at INTO result FROM memory_commit_ledger l
    WHERE l.transaction_id=memory_knowledge_time.transaction_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'historical publication ledger entry is unavailable';
  END IF;
  IF result IS NULL THEN
    IF current_setting('track_commit_timestamp') <> 'on' THEN
      RAISE EXCEPTION 'commit timestamp tracking is unavailable';
    END IF;
    current_xid := pg_snapshot_xmax(pg_current_snapshot())::text::numeric;
    IF abs(current_xid - transaction_id::text::numeric) >= 2147483648 THEN
      RAISE EXCEPTION 'historical transaction is too old to resolve';
    END IF;
    result := pg_xact_commit_timestamp(mod(transaction_id::text::numeric,4294967296)::text::xid);
    IF result IS NULL THEN
      RAISE EXCEPTION 'historical transaction commit time is unavailable';
    END IF;
  END IF;
  RETURN result;
END
$$;
