ALTER TABLE memory_engine_window_runs DROP CONSTRAINT memory_engine_window_runs_status_check;
ALTER TABLE memory_engine_window_runs ADD CONSTRAINT memory_engine_window_runs_status_check
  CHECK (status IN ('ready','submitting','polling','retained','consolidation_submitting',
    'consolidation_polling','consolidated','summary_submitting','summary_polling','summarized',
    'retiring','cleanup','cleaned','skipped'));
