-- Existing attempts retain their exact endpoint and idempotency semantics.
ALTER TABLE memory_profile_extraction_items ADD COLUMN owner_protocol text NOT NULL DEFAULT 'durable-v1'
  CHECK (owner_protocol IN ('durable-v1','extract-v1'));
