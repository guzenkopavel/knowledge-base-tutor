ALTER TABLE memory_scope_grants ADD COLUMN grant_generation uuid NOT NULL DEFAULT gen_random_uuid();

CREATE TABLE memory_context_packets (
    packet_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    principal text NOT NULL, credential_digest bytea NOT NULL, session_id text NOT NULL,
    config_revision integer NOT NULL, branch_rev integer NOT NULL, policy_epoch integer NOT NULL,
    version integer NOT NULL, grant_fingerprint bytea NOT NULL,
    turn_id text, purpose text NOT NULL, as_of timestamptz NOT NULL, expires_at timestamptz NOT NULL,
    CHECK (expires_at > as_of)
);
CREATE INDEX memory_context_packets_expiry ON memory_context_packets (expires_at);
CREATE TABLE memory_context_packet_blocks (
    packet_id text NOT NULL REFERENCES memory_context_packets(packet_id) ON DELETE CASCADE,
    block_index integer NOT NULL CHECK (block_index >= 0),
    record_id text NOT NULL, record_rev integer NOT NULL,
    area text NOT NULL CHECK (area IN ('relation','scene')),
    use_kind text NOT NULL CHECK (use_kind IN ('apply_silently','on_request','may_ask')),
    PRIMARY KEY (packet_id,block_index)
);
