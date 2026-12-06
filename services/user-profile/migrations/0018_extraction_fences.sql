-- A durable cancellation of one internal extraction intent. It contains no
-- user text and survives erasure and late network requests.
CREATE TABLE user_profile_extraction_fences (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    principal text NOT NULL, intention_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,intention_key),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
