-- Published editions retain the verified outline and its source bindings.
CREATE TABLE learning_mastery_editions (
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    edition text NOT NULL,
    preview text NOT NULL REFERENCES learning_previews(id),
    outline jsonb NOT NULL,
    PRIMARY KEY(app_id,tenant_id,edition),
    FOREIGN KEY(app_id,tenant_id,edition) REFERENCES learning_editions(app_id,tenant_id,id)
);
