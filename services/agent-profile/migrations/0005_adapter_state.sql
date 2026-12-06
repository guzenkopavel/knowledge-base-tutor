CREATE TABLE agent_profile_adapter_state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    adapter text NOT NULL CHECK (adapter IN ('sql','payload')),
    generation bigint NOT NULL DEFAULT 1 CHECK (generation > 0)
);
INSERT INTO agent_profile_adapter_state(singleton,adapter) VALUES (true,'sql');
