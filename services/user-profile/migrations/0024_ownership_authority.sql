-- This table is control-plane state in the configured authority database.
-- It is deliberately not copied with application data.
CREATE TABLE user_profile_ownership_authority (
    app_id text PRIMARY KEY REFERENCES applications(app_id),
    owner_id text NOT NULL CHECK (length(owner_id) BETWEEN 1 AND 128),
    epoch bigint NOT NULL CHECK (epoch >= 0),
    transition_id uuid,
    target_id text CHECK (length(target_id) BETWEEN 1 AND 128),
    CHECK ((transition_id IS NULL) = (target_id IS NULL)),
    CHECK (target_id IS NULL OR target_id <> owner_id)
);
