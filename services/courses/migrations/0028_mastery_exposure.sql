-- Older bindings supplied the complete source set to the model.
ALTER TABLE learning_mastery_guards ADD COLUMN scoped boolean NOT NULL DEFAULT false;
CREATE TABLE learning_mastery_exposures (
    binding text NOT NULL REFERENCES learning_mastery_guards(binding),
    fragment text NOT NULL,
    PRIMARY KEY(binding,fragment)
);
