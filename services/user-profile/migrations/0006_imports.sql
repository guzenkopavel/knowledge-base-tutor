-- Trusted import manifests contain digests, never imported profile values.
CREATE TABLE user_profile_import_items (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    import_id text NOT NULL, item_id text NOT NULL, source_revision integer NOT NULL,
    principal text NOT NULL, value_digest bytea NOT NULL CHECK (octet_length(value_digest)=32),
    revoked boolean NOT NULL DEFAULT false,
    PRIMARY KEY (app_id,tenant_id,user_id,import_id,item_id,source_revision)
);
