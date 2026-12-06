-- Preserve existing receipts: prior versions only allowed one user per principal.
ALTER TABLE agent_persona_intentions ADD COLUMN user_id text;
UPDATE agent_persona_intentions i SET user_id = (
  SELECT min(g.user_id) FROM service_subject_grants g
  WHERE (g.app_id,g.tenant_id,g.principal)=(i.app_id,i.tenant_id,i.principal)
  HAVING count(*)=1
);
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM agent_persona_intentions WHERE user_id IS NULL) THEN
    RAISE EXCEPTION 'cannot safely resolve owner of existing persona receipts';
  END IF;
END $$;
ALTER TABLE agent_persona_intentions ALTER COLUMN user_id SET NOT NULL;
ALTER TABLE agent_persona_intentions DROP CONSTRAINT agent_persona_intentions_pkey;
ALTER TABLE agent_persona_intentions ADD PRIMARY KEY (app_id,tenant_id,principal,user_id,operation,intention_key);
