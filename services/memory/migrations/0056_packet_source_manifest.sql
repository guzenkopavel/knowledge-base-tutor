-- Old packets do not have a complete manifest and must remain fail-closed.
ALTER TABLE memory_context_packets ADD COLUMN source_manifest_complete boolean NOT NULL DEFAULT false;
ALTER TABLE memory_context_packets ADD COLUMN identical_input_safe boolean NOT NULL DEFAULT false;
CREATE TABLE memory_context_packet_sources (
    packet_id text NOT NULL REFERENCES memory_context_packets(packet_id) ON DELETE CASCADE,
    source_id text NOT NULL,
    PRIMARY KEY (packet_id,source_id)
);
