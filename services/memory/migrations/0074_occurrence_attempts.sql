-- Internal delivery ledger. No reminder text is duplicated in this table.
CREATE TABLE memory_occurrences (
  app_id text NOT NULL, tenant_id text NOT NULL, occurrence_id text NOT NULL,
  user_id text NOT NULL, persona_id text NOT NULL,
  record_id text NOT NULL REFERENCES memory_records(record_id), due_at timestamptz NOT NULL,
  PRIMARY KEY (app_id,tenant_id,occurrence_id)
);
CREATE TABLE memory_occurrence_attempts (
  app_id text NOT NULL, tenant_id text NOT NULL, occurrence_id text NOT NULL, attempt_id text NOT NULL,
  principal text NOT NULL, session_id text NOT NULL, channel text NOT NULL,
  record_rev integer NOT NULL CHECK (record_rev > 0),
  policy_epoch integer NOT NULL CHECK (policy_epoch > 0),
  send_before timestamptz NOT NULL,
  state text NOT NULL CHECK (state IN ('handed_off','unknown','delivered','not_sent')),
  channel_receipt text,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (app_id,tenant_id,attempt_id),
  FOREIGN KEY (app_id,tenant_id,occurrence_id)
    REFERENCES memory_occurrences(app_id,tenant_id,occurrence_id),
  CHECK (state <> 'delivered' OR channel_receipt IS NOT NULL)
);
CREATE UNIQUE INDEX memory_one_unresolved_occurrence_attempt
  ON memory_occurrence_attempts(app_id,tenant_id,occurrence_id)
  WHERE state <> 'not_sent';
