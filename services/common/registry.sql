-- Apply independently in each service's database, under its own database role.
CREATE TABLE IF NOT EXISTS applications (
    app_id text PRIMARY KEY CHECK (app_id <> ''),
    config_revision bigint NOT NULL CHECK (config_revision > 0),
    config jsonb NOT NULL CHECK (jsonb_typeof(config) = 'object')
);

CREATE TABLE IF NOT EXISTS application_tenants (
    app_id text NOT NULL REFERENCES applications(app_id),
    tenant_id text NOT NULL CHECK (tenant_id <> ''),
    PRIMARY KEY (app_id, tenant_id)
);

CREATE TABLE IF NOT EXISTS credentials (
    credential_digest bytea PRIMARY KEY CHECK (octet_length(credential_digest) = 32),
    app_id text NOT NULL REFERENCES applications(app_id),
    principal text NOT NULL CHECK (principal <> ''),
    permissions text[] NOT NULL,
    revoked_at timestamptz,
    UNIQUE (credential_digest, app_id)
);

CREATE TABLE IF NOT EXISTS credential_tenants (
    credential_digest bytea NOT NULL,
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    PRIMARY KEY (credential_digest, app_id, tenant_id),
    FOREIGN KEY (credential_digest, app_id) REFERENCES credentials(credential_digest, app_id),
    FOREIGN KEY (app_id, tenant_id) REFERENCES application_tenants(app_id, tenant_id)
);
