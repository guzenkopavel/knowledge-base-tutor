-- Existing cursors and snapshots have no evidence snapshot and must expire.
ALTER TABLE user_profile_owner_cursors ADD COLUMN evidence_hash bytea
    CHECK (evidence_hash IS NULL OR octet_length(evidence_hash)=32);
ALTER TABLE user_profile_projection_snapshots ADD COLUMN evidence_hash bytea
    CHECK (evidence_hash IS NULL OR octet_length(evidence_hash)=32);
