-- A mention-only revision keeps the same condition and target. Restore only
-- revisions proved by their durable outbox entry; an unprovable association
-- remains unresolved rather than being guessed from an ambiguous source.
DO $$
DECLARE inserted integer;
BEGIN
  LOOP
    INSERT INTO memory_event_condition_targets (record_id,record_rev,condition_kind,target_record_id)
    SELECT r.record_id,r.rev,previous.condition_kind,previous.target_record_id
    FROM memory_record_revisions r
    JOIN memory_record_revisions old ON old.record_id=r.record_id AND old.rev=r.rev-1 AND old.fact=r.fact
    JOIN memory_event_condition_targets previous ON previous.record_id=old.record_id AND previous.record_rev=old.rev
    WHERE EXISTS (SELECT 1 FROM memory_outbox o WHERE o.kind='record.revised'
      AND o.payload->>'record_id'=r.record_id AND o.payload->>'rev'=r.rev::text
      AND o.payload ? 'initiative')
    ON CONFLICT DO NOTHING;
    GET DIAGNOSTICS inserted = ROW_COUNT;
    EXIT WHEN inserted=0;
  END LOOP;
END $$;
