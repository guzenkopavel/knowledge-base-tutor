-- Additional independent sources for the same extracted assertion. Old queued
-- items have no rows here and retain their exact original replay body.
CREATE TABLE memory_profile_extraction_item_bases (
    window_id text NOT NULL, ordinal integer NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_revision integer NOT NULL CHECK (source_revision > 0),
    start_offset integer NOT NULL CHECK (start_offset >= 0),
    end_offset integer NOT NULL CHECK (end_offset > start_offset),
    proof_id text NOT NULL REFERENCES memory_profile_proofs(proof_id),
    uses_normalized boolean NOT NULL DEFAULT false,
    PRIMARY KEY (window_id,ordinal,source_id), UNIQUE (window_id,proof_id),
    FOREIGN KEY (window_id,ordinal) REFERENCES memory_profile_extraction_items(window_id,ordinal)
);
