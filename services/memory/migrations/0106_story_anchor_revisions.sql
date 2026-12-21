ALTER TABLE memory_stories ADD COLUMN start_revision integer NOT NULL DEFAULT 1
  CHECK (start_revision BETWEEN 1 AND revision);

CREATE INDEX memory_story_changes_by_property
  ON memory_story_changes (story_id,property,revision DESC);
