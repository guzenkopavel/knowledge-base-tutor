-- A corrected record can name a different event. Each revision has its own anchor,
-- and the read path admits only the current revision of the record.
ALTER TABLE memory_story_legacy_links
    DROP CONSTRAINT memory_story_legacy_links_record_id_key,
    ADD UNIQUE (record_id, record_rev);
