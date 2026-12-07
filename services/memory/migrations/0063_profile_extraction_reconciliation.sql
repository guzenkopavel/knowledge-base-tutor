-- Track uncertain owner outcomes without copying fact or source text.
ALTER TABLE memory_profile_extraction_items
    ADD COLUMN fenced boolean NOT NULL DEFAULT false,
    ADD CONSTRAINT memory_profile_extraction_item_resolution CHECK (NOT fenced OR receipt IS NULL);

CREATE TABLE memory_profile_recovery_pending (
    window_id text PRIMARY KEY REFERENCES memory_engine_windows(window_id),
    origin_window_id text NOT NULL REFERENCES memory_engine_windows(window_id),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','blocked')),
    reason text CHECK (reason IS NULL OR reason IN ('legacy_protocol','owner_erased','invalid_sequence')),
    lease_id uuid, lease_until timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX memory_profile_recovery_pending_due ON memory_profile_recovery_pending(next_attempt,created_at);
