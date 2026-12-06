-- Trusted operator provisions contacts; client-supplied IDs never create grants.
CREATE TABLE memory_relationships (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL CHECK (user_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    persona_id text NOT NULL CHECK (persona_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    relation_id text NOT NULL CHECK (relation_id ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    PRIMARY KEY (app_id, tenant_id, user_id, persona_id),
    UNIQUE (app_id, tenant_id, relation_id),
    FOREIGN KEY (app_id, tenant_id) REFERENCES application_tenants (app_id, tenant_id)
);

CREATE TABLE memory_contact_grants (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    principal text NOT NULL CHECK (principal ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    user_id text NOT NULL,
    persona_id text NOT NULL,
    channel text NOT NULL CHECK (channel ~ '^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$'),
    audience text NOT NULL CHECK (audience IN ('private', 'group')),
    PRIMARY KEY (app_id, tenant_id, principal, user_id, persona_id, channel, audience),
    FOREIGN KEY (app_id, tenant_id, user_id, persona_id)
      REFERENCES memory_relationships (app_id, tenant_id, user_id, persona_id)
);
