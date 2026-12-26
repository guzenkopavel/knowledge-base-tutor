ALTER TABLE learning_mastery_commands DROP CONSTRAINT learning_mastery_commands_kind_check;
ALTER TABLE learning_mastery_commands ADD CONSTRAINT learning_mastery_commands_kind_check
    CHECK (kind IN ('create','turn','read','help'));
