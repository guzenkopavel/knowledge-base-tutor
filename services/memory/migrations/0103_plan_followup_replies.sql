CREATE TABLE memory_plan_followup_replies (
    attempt_id text PRIMARY KEY REFERENCES memory_plan_followups(attempt_id) ON DELETE CASCADE,
    source_id text NOT NULL UNIQUE REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    source_rev integer NOT NULL CHECK (source_rev > 0)
);
