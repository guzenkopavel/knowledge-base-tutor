-- The claim order spans all statuses. The status-first index cannot serve
-- ORDER BY next_attempt, created_at LIMIT 1 across this queue.
CREATE INDEX memory_engine_jobs_due ON memory_engine_jobs(next_attempt, created_at);
