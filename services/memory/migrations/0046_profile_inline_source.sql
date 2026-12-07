-- The inline source and intention are committed together before contacting
-- the profile owner. The immutable reference permits safe crash recovery.
ALTER TABLE memory_profile_delegation_intents ADD COLUMN inline_source jsonb;
ALTER TABLE memory_profile_delegation_intents ADD CONSTRAINT memory_inline_source_shape CHECK (
    inline_source IS NULL OR (jsonb_typeof(inline_source) = 'object'
      AND inline_source ?& ARRAY['authority','id','rev'])
);
