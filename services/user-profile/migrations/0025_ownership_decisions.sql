-- The control plane records a committed owner transition atomically with its
-- authority row. These decisions are not copied with application data.
CREATE TABLE user_profile_ownership_decisions (
    app_id text NOT NULL REFERENCES applications(app_id),
    transition_id uuid NOT NULL,
    source_owner text NOT NULL,
    target_owner text NOT NULL,
    source_epoch bigint NOT NULL CHECK (source_epoch >= 0 AND source_epoch < 9223372036854775807),
    committed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,transition_id),
    UNIQUE (app_id,source_epoch),
    CHECK (source_owner <> target_owner)
);
