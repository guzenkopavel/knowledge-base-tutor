-- Older cursors did not account for time-driven changes in the active set.
DELETE FROM memory_record_cursors;
