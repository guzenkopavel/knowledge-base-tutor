-- An admission is bound to a window and exact source revision. Recovery may
-- inherit it only through a separately certified owner-version chain.
CREATE TABLE memory_profile_window_admissions (
    window_id text NOT NULL REFERENCES memory_engine_windows(window_id),
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_rev integer NOT NULL CHECK (source_rev > 0),
    owner_version bigint NOT NULL CHECK (owner_version >= 0),
    PRIMARY KEY (window_id, source_id, source_rev)
);
