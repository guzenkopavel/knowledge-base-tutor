-- Install with workers drained. An unresolved old operation is read-only
-- unless the old worker never left the accepted state.
ALTER TABLE outbox ADD COLUMN dispatch_started boolean NOT NULL DEFAULT false;
UPDATE outbox q SET dispatch_started=true
  FROM operations o WHERE o.op=q.op AND o.state <> 'accepted';
