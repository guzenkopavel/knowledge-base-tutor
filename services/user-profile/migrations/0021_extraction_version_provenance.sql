-- Existing versions are deliberately unclassified. Only a new, atomically
-- committed extracted claim can certify a version as safe for another source.
ALTER TABLE user_profile_outbox
  ADD COLUMN extraction_only boolean NOT NULL DEFAULT false;
