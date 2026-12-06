-- Retry only the formerly unsupported protocol; every other terminal reason
-- remains closed until its own cause is resolved.
UPDATE memory_profile_recovery_pending
SET status='pending', reason=NULL, lease_id=NULL, lease_until=NULL, next_attempt=clock_timestamp()
WHERE status='blocked' AND reason='legacy_protocol';
