-- Older manifests cannot establish which grant generation authorized their
-- contents. NULL therefore makes them stale and eligible for normal cleanup.
ALTER TABLE memory_engine_window_members
  ADD COLUMN scope_grant_generation uuid,
  ADD COLUMN speaker_grant_generation uuid;
