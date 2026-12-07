-- Earlier checkpoints have no trustworthy creation instant and cannot be
-- reconstructed as historical state; newly created checkpoints record it.
ALTER TABLE memory_checkpoints ADD COLUMN created_at timestamptz;
ALTER TABLE memory_checkpoints ALTER COLUMN created_at SET DEFAULT clock_timestamp();
