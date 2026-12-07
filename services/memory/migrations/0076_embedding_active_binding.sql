-- The active model survives disabling or removing the embedding configuration.
-- Only the checked cutover updates this operator-owned binding before changing
-- the application configuration in the same transaction.
CREATE TABLE memory_embedding_active_binding (
    app_id text PRIMARY KEY REFERENCES applications(app_id),
    model_revision text NOT NULL CHECK (length(model_revision) BETWEEN 1 AND 200),
    dimensions integer NOT NULL CHECK (dimensions BETWEEN 1 AND 3072)
);

INSERT INTO memory_embedding_active_binding(app_id,model_revision,dimensions)
SELECT app_id,config->'embeddings'->>'model_revision',
       (config->'embeddings'->>'dimensions')::integer
FROM applications
WHERE jsonb_typeof(config->'embeddings'->'model_revision')='string'
  AND length(config->'embeddings'->>'model_revision') BETWEEN 1 AND 200
  AND jsonb_typeof(config->'embeddings'->'dimensions')='number'
  AND CASE WHEN (config->'embeddings'->>'dimensions') ~ '^[0-9]{1,4}$'
       THEN (config->'embeddings'->>'dimensions')::integer BETWEEN 1 AND 3072 ELSE false END;

CREATE FUNCTION memory_bind_embedding_model() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE cfg jsonb := NEW.config->'embeddings'; model text; dims integer; bound record;
BEGIN
  IF jsonb_typeof(cfg) IS DISTINCT FROM 'object' THEN
    RETURN NEW;
  END IF;
  IF jsonb_typeof(cfg->'model_revision')='string'
     AND length(cfg->>'model_revision') BETWEEN 1 AND 200
     AND jsonb_typeof(cfg->'dimensions')='number'
     AND (CASE WHEN (cfg->>'dimensions') ~ '^[0-9]{1,4}$'
       THEN (cfg->>'dimensions')::integer BETWEEN 1 AND 3072 ELSE false END) THEN
    model := cfg->>'model_revision'; dims := (cfg->>'dimensions')::integer;
    INSERT INTO memory_embedding_active_binding(app_id,model_revision,dimensions)
      VALUES (NEW.app_id,model,dims) ON CONFLICT (app_id) DO NOTHING;
    SELECT model_revision,dimensions INTO bound FROM memory_embedding_active_binding
      WHERE app_id=NEW.app_id FOR UPDATE;
    IF (bound.model_revision,bound.dimensions) IS DISTINCT FROM (model,dims) THEN
      RAISE EXCEPTION 'embedding model change requires checked cutover' USING ERRCODE='23514';
    END IF;
  ELSIF cfg->'enabled'='true'::jsonb THEN
    RAISE EXCEPTION 'enabled embedding model configuration is invalid' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER memory_embedding_binding AFTER INSERT OR UPDATE OF config ON applications
  FOR EACH ROW EXECUTE FUNCTION memory_bind_embedding_model();
