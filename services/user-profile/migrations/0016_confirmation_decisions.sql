-- No fact, proof, or confirmation response is copied into this recovery log.
CREATE TABLE user_profile_confirmation_decisions (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    principal text NOT NULL,
    intention_key text NOT NULL,
    claim_id text NOT NULL,
    intent_id text NOT NULL,
    command_hash bytea NOT NULL CHECK (octet_length(command_hash) = 32),
    evidence_hash bytea NOT NULL CHECK (octet_length(evidence_hash) = 32),
    decision text NOT NULL DEFAULT 'pending' CHECK (decision IN ('pending','commit','abort')),
    resolved_at timestamptz,
    next_attempt timestamptz NOT NULL DEFAULT clock_timestamp(),
    attempts bigint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id, tenant_id, user_id, principal, intention_key),
    UNIQUE (app_id, tenant_id, user_id, intent_id),
    CHECK (resolved_at IS NULL OR decision <> 'pending')
);
CREATE INDEX user_profile_confirmation_unresolved ON user_profile_confirmation_decisions
    (next_attempt, created_at, app_id, tenant_id) WHERE resolved_at IS NULL;
