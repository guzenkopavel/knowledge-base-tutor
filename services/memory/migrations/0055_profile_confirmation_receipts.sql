-- A receipt records the ordering of a user confirmation against revocation.
-- Only hashes are retained; the profile and the source remain their owners.
CREATE TABLE memory_profile_confirmation_receipts (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    principal text NOT NULL,
    intent_id text NOT NULL,
    request_hash bytea NOT NULL CHECK (octet_length(request_hash) = 32),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id, tenant_id, user_id, principal, intent_id),
    FOREIGN KEY (app_id, tenant_id, user_id)
      REFERENCES memory_subject_versions(app_id, tenant_id, user_id)
);
