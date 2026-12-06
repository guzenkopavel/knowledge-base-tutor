-- Public identifiers are scoped by the verified application and tenant.
CREATE TABLE agent_personas (
 app_id text NOT NULL, tenant_id text NOT NULL, persona_id text NOT NULL,
 author_user text NOT NULL, visibility text NOT NULL CHECK (visibility IN ('tenant','private')),
 current_revision bigint NOT NULL CHECK (current_revision>0), retired boolean NOT NULL DEFAULT false,
 PRIMARY KEY(app_id,tenant_id,persona_id),
 FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants(app_id,tenant_id)
);
CREATE TABLE agent_persona_versions (
 app_id text NOT NULL, tenant_id text NOT NULL, persona_id text NOT NULL,
 revision bigint NOT NULL CHECK (revision>0), card jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,persona_id,revision),
 FOREIGN KEY(app_id,tenant_id,persona_id) REFERENCES agent_personas(app_id,tenant_id,persona_id)
);
CREATE TABLE agent_persona_variants (
 app_id text NOT NULL, tenant_id text NOT NULL, persona_id text NOT NULL, owner_user text NOT NULL,
 variant_id text NOT NULL, revision bigint NOT NULL CHECK(revision>0), base_revision bigint NOT NULL,
 overrides jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,persona_id,owner_user,variant_id),
 FOREIGN KEY(app_id,tenant_id,persona_id,base_revision) REFERENCES agent_persona_versions(app_id,tenant_id,persona_id,revision)
);
CREATE TABLE agent_persona_intentions (
 app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL, operation text NOT NULL,
 intention_key text NOT NULL, body_hash bytea NOT NULL CHECK(octet_length(body_hash)=32), response jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 PRIMARY KEY(app_id,tenant_id,principal,operation,intention_key),
 FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants(app_id,tenant_id)
);
CREATE TABLE agent_persona_cursors (
 cursor_id text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
 user_id text NOT NULL, kind text NOT NULL, persona_id text, page_limit int NOT NULL, after_key text NOT NULL,
 expires_at timestamptz NOT NULL DEFAULT clock_timestamp()+interval '24 hours'
);
