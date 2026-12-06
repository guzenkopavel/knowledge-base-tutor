-- Only a value from the operator's published dictionary is stored here;
-- arbitrary source text continues to be reconstructed from its source span.
ALTER TABLE memory_profile_extraction_items ADD COLUMN normalized_value text
  CHECK (normalized_value IS NULL OR length(normalized_value) BETWEEN 1 AND 4096);
