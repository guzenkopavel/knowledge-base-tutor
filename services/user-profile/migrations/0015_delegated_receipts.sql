-- Durable, content-free owner receipts for explicitly trusted Memory calls.
-- Erasure strips the response but retains a barrier against replay.
CREATE TABLE user_profile_delegated_receipts (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    principal text NOT NULL, operation text NOT NULL, intention_key text NOT NULL,
    body_hash bytea NOT NULL CHECK (octet_length(body_hash)=32),
    response jsonb, erased boolean NOT NULL DEFAULT false,
    PRIMARY KEY (app_id,tenant_id,user_id,principal,operation,intention_key),
    CHECK ((erased AND response IS NULL) OR (NOT erased AND response IS NOT NULL))
);
