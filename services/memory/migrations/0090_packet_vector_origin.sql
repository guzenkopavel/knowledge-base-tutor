-- Preserve the origin used in the query digest when a packet is forked.
ALTER TABLE memory_context_packets ADD COLUMN vector_query_origin text;
