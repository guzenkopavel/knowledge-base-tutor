-- Control-plane bindings are not included in an application's portable data.
CREATE TABLE user_profile_owner_storage_bindings (
    owner_id text PRIMARY KEY CHECK (length(owner_id) BETWEEN 1 AND 128),
    storage_id uuid NOT NULL UNIQUE,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
