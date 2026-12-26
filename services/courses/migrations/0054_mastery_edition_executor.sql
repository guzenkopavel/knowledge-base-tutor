-- A published edition retains its executor independently of deployment flags.
CREATE TABLE learning_edition_executors (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    edition text NOT NULL,
    executor text NOT NULL CHECK(executor='deeptutor'),
    PRIMARY KEY(app_id,tenant_id,edition),
    FOREIGN KEY(app_id,tenant_id,edition) REFERENCES learning_editions(app_id,tenant_id,id)
);
CREATE TRIGGER immutable_edition_executor BEFORE UPDATE OR DELETE ON learning_edition_executors
    FOR EACH ROW EXECUTE FUNCTION immutable_edition();
