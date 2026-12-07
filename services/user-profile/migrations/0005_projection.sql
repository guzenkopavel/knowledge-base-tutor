CREATE TABLE user_profile_projection_grants (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL, user_id text NOT NULL,
    persona text NOT NULL, relation_id text NOT NULL, channel text NOT NULL, audience text NOT NULL,
    scene_key text NOT NULL, branch text NOT NULL,
    allow_initiative boolean NOT NULL DEFAULT false,
    grant_version text NOT NULL,
    PRIMARY KEY (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch),
    FOREIGN KEY (app_id,tenant_id,principal,user_id)
      REFERENCES service_subject_grants(app_id,tenant_id,principal,user_id) ON DELETE CASCADE,
    CHECK (audience IN ('private','group'))
);

-- Snapshots and cursors contain only request digests, bounds and versions, never feature values.
CREATE TABLE user_profile_projection_snapshots (
    snapshot_id text PRIMARY KEY,
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, principal text NOT NULL,
    read_id text NOT NULL, request_hash bytea NOT NULL CHECK(octet_length(request_hash)=32),
    profile_version bigint NOT NULL, dictionary_revision integer NOT NULL,
    config_revision integer NOT NULL, grant_version text NOT NULL, expires_at timestamptz NOT NULL,
    UNIQUE (app_id,tenant_id,user_id,principal,read_id),
    FOREIGN KEY (app_id,tenant_id,user_id) REFERENCES user_profile_state(app_id,tenant_id,user_id)
);
CREATE TABLE user_profile_projection_cursors (
    cursor_id text PRIMARY KEY,
    snapshot_id text NOT NULL REFERENCES user_profile_projection_snapshots(snapshot_id) ON DELETE CASCADE,
    row_offset integer NOT NULL CHECK (row_offset >= 0)
);
