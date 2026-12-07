-- Bind owner pagination to the same knowledge cutoff across all pages.
ALTER TABLE user_profile_owner_cursors ADD COLUMN known_at timestamptz;
