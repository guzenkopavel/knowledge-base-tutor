ALTER TABLE user_profile_outbox
    ADD COLUMN lease_id uuid,
    ADD COLUMN lease_until timestamptz,
    ADD COLUMN next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    ADD COLUMN attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0);
CREATE INDEX user_profile_outbox_delivery ON user_profile_outbox(next_attempt,created_at,event_id)
    WHERE delivered_at IS NULL;
