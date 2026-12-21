CREATE INDEX memory_stories_title_search ON memory_stories
  USING gin (to_tsvector('simple',replace(lower(title),'ё','е')));
