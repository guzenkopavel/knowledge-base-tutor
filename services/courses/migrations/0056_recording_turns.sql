-- Closing a call must not scan completed turns from previous lessons.
CREATE INDEX recording_turns_by_call
    ON input_turns (app_id, tenant_id, subject_id, eid, call_id)
    WHERE status = 'recording';
