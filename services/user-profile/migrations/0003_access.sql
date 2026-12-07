CREATE TABLE user_profile_state (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    profile_version bigint NOT NULL DEFAULT 0 CHECK (profile_version >= 0),
    access jsonb NOT NULL DEFAULT '{"readers":{"mode":"product_policy"},"allow_group":false,"excluded_fields":[]}'::jsonb,
    PRIMARY KEY (app_id,tenant_id,user_id),
    FOREIGN KEY (app_id,tenant_id) REFERENCES application_tenants(app_id,tenant_id)
);

CREATE TABLE user_profile_intentions (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    principal text NOT NULL, operation text NOT NULL, intention_key text NOT NULL,
    body_hash bytea NOT NULL CHECK (octet_length(body_hash)=32),
    response jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,principal,operation,intention_key),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);

-- The outbox contains only scope and version, never profile contents.
CREATE TABLE user_profile_outbox (
    event_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    profile_version bigint NOT NULL, kind text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    delivered_at timestamptz,
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
