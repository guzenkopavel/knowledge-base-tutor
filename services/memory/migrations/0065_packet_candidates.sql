-- Old and derived packets lack a complete selection manifest and fail closed.
ALTER TABLE memory_context_packets ADD COLUMN candidate_manifest_complete boolean NOT NULL DEFAULT false;
CREATE TABLE memory_context_packet_candidates (
    packet_id text NOT NULL REFERENCES memory_context_packets(packet_id) ON DELETE CASCADE,
    source_id text NOT NULL,
    PRIMARY KEY (packet_id, source_id)
);
