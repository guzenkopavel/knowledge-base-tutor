-- Existing evidence has no group audience attestation and therefore stays private.
ALTER TABLE user_profile_import_items ADD COLUMN allow_group boolean NOT NULL DEFAULT false;
