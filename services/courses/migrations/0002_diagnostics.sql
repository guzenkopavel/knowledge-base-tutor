ALTER TABLE operations ADD COLUMN tries integer NOT NULL DEFAULT 0,
 ADD COLUMN completed_at timestamptz,
 ADD COLUMN reason_code text,
 ADD COLUMN contract_version text NOT NULL DEFAULT '1';
ALTER TABLE bindings ADD COLUMN retained_until timestamptz;
CREATE INDEX due_outbox ON outbox(available) WHERE available IS NOT NULL;

