-- Pending intents survive process loss. They contain hashes and owner-side
-- identifiers, not the user's fact or source text. They must not be expired
-- blindly: a timed-out call may already have committed at the owner.
CREATE TABLE memory_profile_delegation_intents (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    persona_id text NOT NULL, principal text NOT NULL, session_id text NOT NULL,
    operation text NOT NULL, client_key text NOT NULL,
    command_hash bytea NOT NULL CHECK (octet_length(command_hash)=32),
    owner_key text NOT NULL UNIQUE, owner_version bigint NOT NULL CHECK (owner_version>=0),
    owner_claim_id text, owner_revision bigint CHECK (owner_revision>0),
    proof_ids text[] NOT NULL DEFAULT '{}',
    policy_epoch bigint NOT NULL, branch_rev bigint NOT NULL, config_revision bigint NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (app_id,tenant_id,principal,session_id,operation,client_key),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES memory_subject_versions(app_id,tenant_id,user_id)
);
