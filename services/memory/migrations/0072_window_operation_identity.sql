-- Existing windows do not prove which retain incarnation they used.
ALTER TABLE memory_engine_window_members ADD COLUMN retain_operation_id uuid;
