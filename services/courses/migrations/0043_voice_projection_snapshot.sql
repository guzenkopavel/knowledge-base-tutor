-- Preserve the authorized projection at speak time for historical receipts.
-- Existing outputs have no proven projection and remain unverified.
ALTER TABLE learning_mastery_voice_outputs ADD COLUMN projection_snapshot jsonb;
