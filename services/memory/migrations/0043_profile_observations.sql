-- The counters belong to different authorities and are never compared.
-- A subject barrier records a profile version observed by Memory at that barrier.
CREATE TABLE memory_profile_observations (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    memory_version bigint NOT NULL CHECK (memory_version >= 0),
    profile_version bigint NOT NULL CHECK (profile_version >= 0),
    PRIMARY KEY (app_id,tenant_id,user_id,memory_version),
    FOREIGN KEY (app_id,tenant_id,user_id)
      REFERENCES memory_subject_versions(app_id,tenant_id,user_id)
);
