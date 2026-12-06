ALTER TABLE memory_context_packets ADD COLUMN view jsonb NOT NULL DEFAULT '{"mode":"live"}'::jsonb;
ALTER TABLE memory_context_packets ADD COLUMN known_at timestamptz;
UPDATE memory_context_packets SET known_at=as_of;
ALTER TABLE memory_context_packets ALTER COLUMN known_at SET NOT NULL;
ALTER TABLE memory_context_packet_blocks ADD COLUMN reading text NOT NULL DEFAULT 'live'
  CHECK (reading IN ('live','historical'));
