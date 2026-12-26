ALTER TABLE learning_outcome_changes
    ADD COLUMN revision_phase text NOT NULL DEFAULT 'none',
    ADD COLUMN revision jsonb NOT NULL DEFAULT '{}'::jsonb;
