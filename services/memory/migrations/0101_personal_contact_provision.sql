-- A durable provisioning receipt is intentionally independent of live grants.
-- Removing a grant does not remove this receipt or authorize recreating it.
CREATE TABLE memory_personal_contacts (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    channel text NOT NULL, target_principal text NOT NULL, agent_id text NOT NULL, relation_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id,channel),
    UNIQUE (app_id,tenant_id,relation_id)
);
CREATE TABLE memory_personal_contact_intentions (
    app_id text NOT NULL, principal text NOT NULL, intention_key text NOT NULL, body_hash bytea NOT NULL,
    tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL, channel text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,principal,intention_key),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id,channel)
      REFERENCES memory_personal_contacts (app_id,tenant_id,user_id,persona_id,channel)
);
