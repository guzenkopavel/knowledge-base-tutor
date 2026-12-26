ALTER TABLE learning_authoring_blocks
    ADD COLUMN draft jsonb,
    ADD COLUMN draft_command text,
    ADD COLUMN draft_binding text;
