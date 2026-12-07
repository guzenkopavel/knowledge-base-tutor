-- Record exclusions without copying message text; they must not disappear
-- merely because the other sources in the window completed successfully.
CREATE TABLE memory_profile_extraction_exclusions (
    window_id text NOT NULL REFERENCES memory_engine_windows(window_id),
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    reason text NOT NULL CHECK (reason IN ('missing_baseline','owner_version_changed')),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (window_id,source_id,source_rev)
);
