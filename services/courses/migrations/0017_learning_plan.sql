-- Reservations do not create student observations or mutate external deadlines.
CREATE TABLE learning_plans (
    app_id text, tenant_id text, subject_id text,
    version bigint NOT NULL CHECK(version>0),
    preferences jsonb NOT NULL,
    PRIMARY KEY(app_id,tenant_id,subject_id),
    FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);
