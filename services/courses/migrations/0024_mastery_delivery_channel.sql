ALTER TABLE learning_mastery_delivery ADD COLUMN channel text NOT NULL DEFAULT 'web'
    CHECK (channel IN ('web','voice'));
