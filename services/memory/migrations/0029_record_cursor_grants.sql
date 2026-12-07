-- Old owner cursors did not bind the credential, application configuration or
-- generation of contact grants, so they cannot safely be continued.
DELETE FROM memory_record_cursors;
ALTER TABLE memory_record_cursors
  ADD COLUMN credential_digest bytea NOT NULL,
  ADD COLUMN config_revision integer NOT NULL,
  ADD COLUMN grant_fingerprint bytea NOT NULL;
