-- Identify the reservation that closed a source; unmarked legacy closures are
-- intentionally not reopened automatically.
ALTER TABLE user_profile_transfer_gates ADD COLUMN closure_transition uuid;

CREATE TABLE user_profile_ownership_aborts (
    app_id text NOT NULL REFERENCES applications(app_id),
    transition_id uuid NOT NULL,
    source_owner text NOT NULL,
    target_owner text NOT NULL,
    source_epoch bigint NOT NULL CHECK (source_epoch >= 0),
    aborted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id, transition_id),
    CHECK (source_owner <> target_owner)
);
