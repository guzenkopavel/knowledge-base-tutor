CREATE TABLE service_subject_grants (
    app_id text, tenant_id text, principal text, user_id text,
    PRIMARY KEY(app_id,tenant_id,principal,user_id),
    FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants
);

CREATE TABLE collections (
    id text PRIMARY KEY,
    app text NOT NULL, tenant text NOT NULL, subject text NOT NULL,
    visibility text NOT NULL CHECK(visibility IN ('shared','tenant','personal')),
    title text NOT NULL,
    policy bigint NOT NULL DEFAULT 0,
    CHECK((visibility='personal')=(subject<>'')),
    FOREIGN KEY(app,tenant) REFERENCES application_tenants
);

CREATE TABLE revisions (
    collection text REFERENCES collections, object_id text, revision bigint CHECK(revision>0),
    kind text NOT NULL, digest text NOT NULL, document jsonb NOT NULL,
    index_text text NOT NULL,
    PRIMARY KEY(collection,object_id,revision)
);
CREATE INDEX revisions_search ON revisions USING gin(to_tsvector('simple',index_text));
CREATE INDEX revisions_digest ON revisions(collection,digest);

CREATE FUNCTION immutable_record() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable library record'; END $$;
CREATE TRIGGER immutable_revision BEFORE UPDATE OR DELETE ON revisions
    FOR EACH ROW EXECUTE FUNCTION immutable_record();

CREATE TABLE licenses (
    collection text, object_id text, revision bigint, rights text[] NOT NULL,
    PRIMARY KEY(collection,object_id,revision),
    FOREIGN KEY(collection,object_id,revision) REFERENCES revisions
);
CREATE TABLE grants (
    collection text REFERENCES collections, app text, tenant text, subject text,
    object_id text, revision bigint, rights text[] NOT NULL,
    PRIMARY KEY(collection,app,tenant,subject,object_id,revision),
    FOREIGN KEY(app,tenant) REFERENCES application_tenants,
    CHECK((object_id='')=(revision=0))
);
CREATE INDEX granted_collections ON grants(app,tenant,subject,collection);

CREATE TABLE operations (
    id text PRIMARY KEY, app text NOT NULL, tenant text NOT NULL,
    principal text NOT NULL, subject text NOT NULL,
    key text NOT NULL, fingerprint text NOT NULL, action text NOT NULL,
    collection text REFERENCES collections, required_right text,
    receipt jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    UNIQUE(app,tenant,principal,subject,key)
);
