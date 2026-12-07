-- Only opaque profile view IDs are persisted; values and vectors remain with
-- the profile owner and embedding provider respectively. NULL identifies a
-- cursor issued before semantic matching was introduced.
ALTER TABLE memory_profile_changes_cursors ADD COLUMN semantic_matches jsonb;
