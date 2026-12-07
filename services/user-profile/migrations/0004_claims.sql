CREATE TABLE user_profile_claims (
    claim_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    current_revision integer NOT NULL CHECK (current_revision > 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
CREATE INDEX user_profile_claims_owner ON user_profile_claims(app_id,tenant_id,user_id,created_at,claim_id);

-- A digest of the form/field/qualifier is enough to prevent replay after removal.
CREATE TABLE user_profile_form_basis (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    basis_hash bytea NOT NULL CHECK (octet_length(basis_hash)=32),
    claim_id text REFERENCES user_profile_claims(claim_id) ON DELETE SET NULL,
    revoked boolean NOT NULL DEFAULT false,
    PRIMARY KEY (app_id,tenant_id,user_id,basis_hash),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);

CREATE TABLE user_profile_claim_revisions (
    claim_id text NOT NULL REFERENCES user_profile_claims(claim_id),
    revision integer NOT NULL CHECK (revision > 0),
    profile_version bigint NOT NULL,
    state text NOT NULL CHECK (state IN ('active','candidate','disputed','forgotten','rejected')),
    fact jsonb NOT NULL,
    qualifier jsonb NOT NULL,
    basis jsonb NOT NULL,
    initiative text NOT NULL CHECK (initiative IN ('allow','deny')),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (claim_id,revision)
);

CREATE TABLE user_profile_owner_cursors (
    cursor_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, principal text NOT NULL,
    profile_version bigint NOT NULL, dictionary_revision integer NOT NULL,
    state_filter text, page_limit integer NOT NULL CHECK (page_limit BETWEEN 1 AND 100),
    after_created timestamptz NOT NULL, after_claim_id text NOT NULL,
    expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '24 hours',
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
