-- Durable, scoped dependency barriers; no fact value or message content is stored.
CREATE TABLE user_profile_source_barriers (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    source_id text NOT NULL, source_epoch bigint NOT NULL CHECK (source_epoch >= 0),
    source_revision bigint NOT NULL CHECK (source_revision > 0),
    PRIMARY KEY (app_id,tenant_id,user_id,source_id),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
CREATE TABLE user_profile_source_events (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    event_id text NOT NULL, body_hash bytea NOT NULL CHECK (octet_length(body_hash)=32),
    PRIMARY KEY (app_id,tenant_id,user_id,event_id),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
