-- Provisioned only by the trusted operator; client selectors never create grants.
CREATE TABLE service_subject_grants (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    principal text NOT NULL CHECK (principal ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    user_id text NOT NULL CHECK (user_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    PRIMARY KEY (app_id, tenant_id, principal, user_id),
    FOREIGN KEY (app_id, tenant_id) REFERENCES application_tenants (app_id, tenant_id)
);
