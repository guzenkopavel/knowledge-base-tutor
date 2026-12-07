-- Old queued items were exclusively hypotheses; preserve their exact replay body.
ALTER TABLE memory_profile_extraction_items ADD COLUMN fact_kind text NOT NULL DEFAULT 'hypothesis'
  CHECK (fact_kind IN ('hypothesis','stated_fact','stated_preference'));
