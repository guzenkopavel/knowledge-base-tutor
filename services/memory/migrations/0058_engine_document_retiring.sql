ALTER TABLE memory_engine_jobs DROP CONSTRAINT memory_engine_jobs_status_check;
ALTER TABLE memory_engine_jobs ADD CONSTRAINT memory_engine_jobs_status_check
  CHECK (status IN ('ready','submitting','polling','published','retiring','cleanup','cleaned','skipped'));
