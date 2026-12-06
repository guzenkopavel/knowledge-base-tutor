-- The cached value was obtained from the owner before any source that uses it.
-- It is scoped to an exact application configuration and cannot establish a
-- newer owner state. Extraction still checks the owner before publishing.
CREATE TABLE memory_profile_owner_version_cache (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    config_revision bigint NOT NULL CHECK (config_revision >= 0),
    owner_version bigint NOT NULL CHECK (owner_version >= 0),
    PRIMARY KEY (app_id,tenant_id,user_id,config_revision)
);
