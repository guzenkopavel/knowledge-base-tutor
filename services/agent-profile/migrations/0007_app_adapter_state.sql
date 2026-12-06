-- Existing installations retain their current selection for every application.
CREATE TABLE agent_profile_app_adapters (
    app_id text PRIMARY KEY REFERENCES applications(app_id),
    adapter text NOT NULL CHECK (adapter IN ('sql','payload')),
    generation bigint NOT NULL DEFAULT 1 CHECK (generation > 0)
);
INSERT INTO agent_profile_app_adapters(app_id,adapter,generation)
SELECT a.app_id,s.adapter,s.generation FROM applications a CROSS JOIN agent_profile_adapter_state s
WHERE s.singleton=true;

-- The installation default applies only when an application is registered;
-- restarting the service must never move an existing application.
CREATE FUNCTION agent_profile_initialize_adapter() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO agent_profile_app_adapters(app_id,adapter)
    SELECT NEW.app_id,adapter FROM agent_profile_adapter_state WHERE singleton=true FOR SHARE;
    RETURN NEW;
END $$;
CREATE TRIGGER agent_profile_application_adapter AFTER INSERT ON applications
FOR EACH ROW EXECUTE FUNCTION agent_profile_initialize_adapter();
