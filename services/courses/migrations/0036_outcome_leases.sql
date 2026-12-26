ALTER TABLE learning_outcome_changes ADD COLUMN lease text, ADD COLUMN expires timestamptz;
ALTER TABLE learning_intent_selections ADD COLUMN lease text, ADD COLUMN expires timestamptz;
