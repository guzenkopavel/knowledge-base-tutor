-- Learner settings never grant evidence or write to shared Library objects.
CREATE TABLE learning_preferences (
    app_id text, tenant_id text, subject_id text,
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    consent bigint NOT NULL DEFAULT 1 CHECK (consent > 0),
    settings jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (app_id,tenant_id,subject_id),
    FOREIGN KEY (app_id,tenant_id,subject_id) REFERENCES accounts
);

-- Empty meeting denotes an explicit agreement scoped to this pair and course.
CREATE TABLE learning_requests (
    app_id text, tenant_id text, subject_id text,
    teacher text, course text, meeting text,
    settings jsonb NOT NULL, expires timestamptz,
    PRIMARY KEY (app_id,tenant_id,subject_id,teacher,course,meeting),
    FOREIGN KEY (app_id,tenant_id,subject_id) REFERENCES learning_preferences,
    FOREIGN KEY (app_id,tenant_id,teacher) REFERENCES accounts,
    CHECK ((meeting='') = (expires IS NULL))
);

-- One opaque source per owner. No conversation contents, transcripts or pair history.
CREATE TABLE learning_hypotheses (
    app_id text, tenant_id text, subject_id text,
    source text, contact text NOT NULL, teacher text NOT NULL,
    consent bigint NOT NULL, account_revision bigint NOT NULL, teacher_revision bigint NOT NULL,
    skill text, state text NOT NULL CHECK (state IN ('pending','active','dismissed','revoked')),
    offer text NOT NULL CHECK (offer IN ('none','pending','shown','declined','cancelled')),
    revision bigint NOT NULL DEFAULT 1,
    PRIMARY KEY (app_id,tenant_id,subject_id,source),
    FOREIGN KEY (app_id,tenant_id,subject_id) REFERENCES learning_preferences,
    FOREIGN KEY (app_id,tenant_id,teacher) REFERENCES accounts
);
