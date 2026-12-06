-- NULL is deliberately untrusted: an older attempt cannot prove which grants
-- were in force during its external execution.
ALTER TABLE memory_engine_jobs ADD COLUMN scope_grant_generation uuid;
ALTER TABLE memory_engine_jobs ADD COLUMN speaker_grant_generation uuid;
