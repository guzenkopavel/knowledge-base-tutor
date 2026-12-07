ALTER TABLE memory_context_packets ADD COLUMN checkpoint_id text;

-- Older summaries may have been produced from generated but undelivered text.
-- Force their regeneration under the confirmed-delivery rule.
UPDATE memory_checkpoints SET expires_at=LEAST(expires_at, clock_timestamp());
