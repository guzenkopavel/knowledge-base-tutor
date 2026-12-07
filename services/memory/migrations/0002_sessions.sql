-- Grants are specific to a scene/branch; existing trusted contacts start in reality/main.
CREATE TABLE memory_scope_grants (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
    user_id text NOT NULL, persona_id text NOT NULL, channel text NOT NULL, audience text NOT NULL,
    scene_key text NOT NULL DEFAULT '', branch text NOT NULL DEFAULT 'main',
    CHECK (scene_key = '' OR scene_key ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    CHECK (branch ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    PRIMARY KEY (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch),
    FOREIGN KEY (app_id,tenant_id,principal,user_id,persona_id,channel,audience)
      REFERENCES memory_contact_grants (app_id,tenant_id,principal,user_id,persona_id,channel,audience)
);
INSERT INTO memory_scope_grants (app_id,tenant_id,principal,user_id,persona_id,channel,audience)
SELECT app_id,tenant_id,principal,user_id,persona_id,channel,audience FROM memory_contact_grants;

CREATE TABLE memory_subject_versions (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
    version integer NOT NULL DEFAULT 0 CHECK (version >= 0),
    PRIMARY KEY (app_id,tenant_id,user_id),
    FOREIGN KEY (app_id,tenant_id) REFERENCES application_tenants (app_id,tenant_id)
);
CREATE TABLE memory_pair_policies (
    app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    policy_ref text NOT NULL, read_enabled boolean NOT NULL, write_enabled boolean NOT NULL,
    policy_epoch integer NOT NULL DEFAULT 1 CHECK (policy_epoch >= 0),
    write_ref text NOT NULL,
    PRIMARY KEY (app_id,tenant_id,user_id,persona_id),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships (app_id,tenant_id,user_id,persona_id)
);
CREATE TABLE memory_sessions (
    session_id text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL,
    client_session text NOT NULL, user_id text NOT NULL, persona_id text NOT NULL,
    channel text NOT NULL, audience text NOT NULL, scene_key text NOT NULL DEFAULT '', branch text NOT NULL,
    branch_rev integer NOT NULL DEFAULT 1 CHECK (branch_rev >= 0),
    last_seq integer NOT NULL DEFAULT 0 CHECK (last_seq >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (app_id,client_session),
    FOREIGN KEY (app_id,tenant_id,user_id,persona_id)
      REFERENCES memory_relationships (app_id,tenant_id,user_id,persona_id)
);
CREATE TABLE memory_intentions (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
    operation text NOT NULL, target text NOT NULL, key text NOT NULL,
    body_hash bytea NOT NULL CHECK (octet_length(body_hash) = 32),
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (app_id,tenant_id,principal,operation,target,key)
);
