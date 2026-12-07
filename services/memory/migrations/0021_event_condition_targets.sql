-- Bind an event-based condition to one logical event record, not merely to a
-- sentence which could support several different events.
CREATE TABLE memory_event_condition_targets (
    record_id text NOT NULL,
    record_rev integer NOT NULL,
    condition_kind text NOT NULL CHECK (condition_kind IN ('until','after')),
    target_record_id text NOT NULL REFERENCES memory_records(record_id),
    PRIMARY KEY (record_id,record_rev,condition_kind),
    FOREIGN KEY (record_id,record_rev) REFERENCES memory_record_revisions(record_id,rev),
    CHECK (record_id <> target_record_id)
);
CREATE INDEX memory_event_condition_targets_target ON memory_event_condition_targets(target_record_id);
