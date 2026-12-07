-- Existing unresolved intentions may have reached an owner without the
-- durable protocol; only new intentions can safely retry after 24 hours.
ALTER TABLE memory_profile_delegation_intents ADD COLUMN owner_protocol text NOT NULL DEFAULT 'legacy'
    CHECK (owner_protocol IN ('legacy','durable-v1'));
