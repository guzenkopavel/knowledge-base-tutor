CREATE TABLE learning_editions (
    app_id text, tenant_id text, id text, course text NOT NULL,
    edition text NOT NULL, digest text NOT NULL, manifest jsonb NOT NULL,
    compiled jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(app_id,tenant_id,id), UNIQUE(app_id,tenant_id,course,edition),
    FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants
);
CREATE TRIGGER fixed_learning_edition BEFORE UPDATE OR DELETE ON learning_editions
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();

CREATE TABLE learning_courses (
    app_id text, tenant_id text, course text, edition_id text NOT NULL, version bigint NOT NULL,
    PRIMARY KEY(app_id,tenant_id,course),
    FOREIGN KEY(app_id,tenant_id,edition_id) REFERENCES learning_editions
);
CREATE TABLE learning_placements (
    app_id text, tenant_id text, edition_id text, placement text,
    kind text, ref jsonb NOT NULL, purpose text NOT NULL,
    PRIMARY KEY(app_id,tenant_id,edition_id,placement,kind),
    FOREIGN KEY(app_id,tenant_id,edition_id) REFERENCES learning_editions
);
CREATE INDEX by_learning_reference ON learning_placements(app_id,tenant_id,(ref->>'collectionId'),(ref->>'objectId'),(ref->>'revision'));
CREATE TABLE learning_previews (
    id text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
    digest text NOT NULL, report jsonb NOT NULL, manifest jsonb NOT NULL, created timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);
