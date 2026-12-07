-- A marker proves which exact initial registration created a remote owner.
-- It permits retry after an uncertain authority commit without adopting an
-- unrelated pre-existing application in the destination database.
CREATE TABLE user_profile_bootstrap_markers (
    app_id text PRIMARY KEY REFERENCES applications(app_id),
    manifest_hash bytea NOT NULL CHECK (octet_length(manifest_hash) = 32)
);
