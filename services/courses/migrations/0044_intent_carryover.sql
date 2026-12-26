-- Preserve the learner's explicit choice alongside the immutable selection.
ALTER TABLE learning_intent_selections ADD COLUMN carryover jsonb;
