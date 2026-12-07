-- A reordering of the same words may be a repeat. Return an ordered multiset,
-- retaining repeated words; differences remain conservatively distinct.
CREATE FUNCTION memory_profile_utterance_words(value text) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT AS $$
  SELECT COALESCE(array_agg(word COLLATE "C" ORDER BY word COLLATE "C"),ARRAY[]::text[])
  FROM regexp_split_to_table(lower(value), '[^[:alnum:]_]+') AS word
  WHERE word<>''
$$;
