-- Only trusted Memory processing may issue proof records. The fact itself is
-- not duplicated here; its canonical digest binds every field and qualifier.
CREATE TABLE memory_profile_proofs (
    proof_id text PRIMARY KEY,
    dependency_id text NOT NULL UNIQUE,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    source_revision integer NOT NULL CHECK (source_revision > 0),
    source_epoch integer NOT NULL CHECK (source_epoch >= 0),
    value_hash bytea NOT NULL CHECK (octet_length(value_hash)=32),
    commit_transaction xid8,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES memory_subject_versions(app_id,tenant_id,user_id)
);
CREATE INDEX memory_profile_proofs_source ON memory_profile_proofs(app_id,tenant_id,user_id,source_id);
CREATE TRIGGER memory_profile_proofs_commit BEFORE INSERT ON memory_profile_proofs
    FOR EACH ROW EXECUTE FUNCTION memory_stage_commit_transaction();
