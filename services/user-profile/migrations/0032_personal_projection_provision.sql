-- A personal projection has an explicit field allowlist. NULL preserves the
-- previous operator-provisioned grant semantics.
ALTER TABLE user_profile_projection_grants ADD COLUMN allowed_fields jsonb
  CHECK (allowed_fields IS NULL OR (jsonb_typeof(allowed_fields)='array' AND jsonb_array_length(allowed_fields)<=100));

-- Receipts survive deletion of live grants and prevent automatic re-grants.
-- They are transferred with the owning application's other Profile data.
CREATE TABLE user_profile_personal_subjects (
  app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
  principals jsonb NOT NULL,
  PRIMARY KEY (app_id,tenant_id,user_id)
);
CREATE TABLE user_profile_personal_projections (
  app_id text NOT NULL, tenant_id text NOT NULL, user_id text NOT NULL,
  persona text NOT NULL, relation_id text NOT NULL, reader text NOT NULL,
  allowed_fields jsonb NOT NULL, allow_initiative boolean NOT NULL, grant_version text NOT NULL,
  PRIMARY KEY (app_id,tenant_id,user_id,persona)
);
CREATE TABLE user_profile_personal_intentions (
  app_id text NOT NULL, principal text NOT NULL, intention_key text NOT NULL,
  body_hash bytea NOT NULL CHECK(octet_length(body_hash)=32),
  PRIMARY KEY (app_id,principal,intention_key)
);
