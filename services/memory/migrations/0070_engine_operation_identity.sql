-- A stable local source job may eventually need a fresh external attempt after
-- the previous document and operation have been fenced and removed.
ALTER TABLE memory_engine_jobs ADD COLUMN operation_id uuid;
UPDATE memory_engine_jobs SET operation_id=job_id;
ALTER TABLE memory_engine_jobs ALTER COLUMN operation_id SET NOT NULL;
ALTER TABLE memory_engine_jobs ADD CONSTRAINT memory_engine_operation_id_unique UNIQUE (operation_id);
