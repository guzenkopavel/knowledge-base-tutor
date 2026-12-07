-- Recovery certifies a subject's complete version interval from this durable
-- journal. Avoid scanning unrelated applications and users as it grows.
CREATE INDEX user_profile_outbox_subject_version
    ON user_profile_outbox (app_id, tenant_id, user_id, profile_version);
