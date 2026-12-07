-- Notifications are scoped independently of chat/contact grants. The service
-- principal must have an operator-provisioned grant for this exact subject.
CREATE TABLE memory_profile_notifier_grants (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL, user_id text NOT NULL,
    PRIMARY KEY (app_id,tenant_id,principal,user_id),
    FOREIGN KEY (app_id,tenant_id) REFERENCES application_tenants(app_id,tenant_id)
);
CREATE TABLE memory_profile_notice_state (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    highest_seen bigint NOT NULL DEFAULT 0 CHECK (highest_seen >= 0),
    contiguous_version bigint NOT NULL DEFAULT 0 CHECK (contiguous_version >= 0),
    PRIMARY KEY (app_id,tenant_id,user_id),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES memory_subject_versions(app_id,tenant_id,user_id)
);
CREATE TABLE memory_profile_notice_events (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    event_id text NOT NULL, profile_version bigint NOT NULL CHECK (profile_version >= 0),
    PRIMARY KEY (app_id,tenant_id,user_id,event_id),
    UNIQUE (app_id,tenant_id,user_id,profile_version),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES memory_profile_notice_state(app_id,tenant_id,user_id)
);
CREATE TABLE memory_profile_notice_receipts (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, principal text NOT NULL,
    intention_key text NOT NULL, body_hash bytea NOT NULL CHECK (octet_length(body_hash)=32),
    response jsonb NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,principal,intention_key),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES memory_profile_notice_state(app_id,tenant_id,user_id)
);
