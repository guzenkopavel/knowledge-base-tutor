ALTER TABLE delivery_parts ADD COLUMN span_start integer NOT NULL DEFAULT 0,
 ADD COLUMN span_end integer NOT NULL DEFAULT 0, ADD COLUMN call_id text;
CREATE TABLE lesson_messages (
 app_id text,tenant_id text,subject_id text,eid text,
 message_id text PRIMARY KEY,session_hash text REFERENCES sessions ON DELETE CASCADE,
 key_hash text NOT NULL, fingerprint text NOT NULL, scope_rev text NOT NULL,
 generation bigint NOT NULL, content_digest text, ciphertext bytea, packet_id text, unit_id text,
 shown_at timestamptz, expires_at timestamptz NOT NULL DEFAULT now()+interval '30 minutes',
 UNIQUE(app_id,tenant_id,subject_id,key_hash),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE TABLE memory_dispatch (
 app_id text,tenant_id text,subject_id text,eid text,source_id text PRIMARY KEY,source_rev integer NOT NULL DEFAULT 1,
 purpose text NOT NULL,agent_id text NOT NULL,scene_id text,lesson_id text NOT NULL,
 actor_rev bigint NOT NULL, state text NOT NULL DEFAULT 'queued', remote_receipt jsonb,
 ciphertext bytea, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '24 hours',
 lease text, next_try timestamptz NOT NULL DEFAULT now(), tries integer NOT NULL DEFAULT 0,
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE INDEX dispatch_eligible ON memory_dispatch(next_try) WHERE ciphertext IS NOT NULL;
