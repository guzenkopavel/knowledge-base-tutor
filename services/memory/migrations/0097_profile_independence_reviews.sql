-- A review is specific to two immutable source revisions and a complete fact.
-- It contains no message text; reusing it never sends a revoked source to a
-- model. The worker inserts it only in its publication transaction after both
-- sources and their grants have been rechecked.
CREATE TABLE memory_profile_independence_reviews (
    later_source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    later_revision integer NOT NULL CHECK (later_revision > 0),
    earlier_source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    earlier_revision integer NOT NULL CHECK (earlier_revision > 0),
    fact_hash bytea NOT NULL,
    reviewed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (later_source_id,later_revision,earlier_source_id,earlier_revision,fact_hash),
    CHECK (later_source_id <> earlier_source_id)
);
