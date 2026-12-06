ALTER TABLE memory_intentions ADD COLUMN response jsonb;
CREATE TABLE memory_policy_intervals (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    policy_epoch integer NOT NULL CHECK (policy_epoch >= 0),
    paused_from timestamptz NOT NULL, paused_until timestamptz,
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id,policy_epoch),
    CHECK (paused_until IS NULL OR paused_until >= paused_from),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_pair_policies (app_id,tenant_id,user_id,persona_id)
);
CREATE TABLE memory_outbox (
    outbox_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    version integer NOT NULL, kind text NOT NULL, payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(), delivered_at timestamptz,
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships (app_id,tenant_id,user_id,persona_id)
);
