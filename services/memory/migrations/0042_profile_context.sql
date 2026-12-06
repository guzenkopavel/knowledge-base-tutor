-- Store only the authorization request and references, never profile values.
ALTER TABLE memory_context_packets ADD COLUMN profile_request jsonb;
ALTER TABLE memory_context_packets ADD COLUMN profile_snapshot text;
ALTER TABLE memory_context_packets ADD COLUMN profile_version bigint;
ALTER TABLE memory_context_packets ADD COLUMN profile_dictionary integer;
ALTER TABLE memory_context_packets ADD COLUMN profile_value_hash bytea;
CREATE TABLE memory_context_profile_blocks (
    packet_id text NOT NULL REFERENCES memory_context_packets(packet_id) ON DELETE CASCADE,
    block_index integer NOT NULL CHECK (block_index >= 0),
    view_id text NOT NULL, revision integer NOT NULL CHECK (revision > 0),
    use_kind text NOT NULL CHECK (use_kind IN ('apply_silently','on_request','may_ask')),
    PRIMARY KEY(packet_id,block_index)
);
