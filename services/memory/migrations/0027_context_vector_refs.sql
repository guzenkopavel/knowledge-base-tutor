-- An anchor retains only source references and a packet-specific query digest.
ALTER TABLE memory_context_packets ADD COLUMN vector_query_digest bytea;
ALTER TABLE memory_context_packets ADD COLUMN vector_refs jsonb NOT NULL DEFAULT '[]'::jsonb
  CHECK (jsonb_typeof(vector_refs)='array' AND jsonb_array_length(vector_refs)<=64);
