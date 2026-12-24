-- The original answer and delivery remain the only copies of the text.
CREATE TABLE memory_agent_actions (
    window_id text NOT NULL REFERENCES memory_engine_windows(window_id) ON DELETE CASCADE,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    source_rev integer NOT NULL,
    delivery_id text NOT NULL REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    delivery_rev integer NOT NULL,
    action_kind text NOT NULL CHECK (action_kind IN ('commitment','confirmation','assignment','information')),
    PRIMARY KEY(window_id,source_id,source_rev)
);
CREATE TABLE memory_window_supersessions (
    window_id text NOT NULL REFERENCES memory_engine_windows(window_id) ON DELETE CASCADE,
    prior_id text NOT NULL,
    newer_id text NOT NULL,
    prior_revision integer NOT NULL,
    owner_version bigint NOT NULL,
    owner_key text NOT NULL UNIQUE,
    completed boolean NOT NULL DEFAULT false,
    PRIMARY KEY(window_id,prior_id)
);
