-- Surface terminal owner conflicts and missing pinned state for operator review.
ALTER TABLE memory_profile_recovery_pending
  DROP CONSTRAINT memory_profile_recovery_pending_reason_check;
ALTER TABLE memory_profile_recovery_pending
  ADD CONSTRAINT memory_profile_recovery_pending_reason_check CHECK
    (reason IS NULL OR reason IN ('legacy_protocol','owner_erased','invalid_sequence',
                                   'owner_conflict','missing_baseline'));
