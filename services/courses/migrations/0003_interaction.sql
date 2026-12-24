CREATE TABLE lesson_sessions (
 app_id text, tenant_id text, subject_id text, eid text,
 lesson_id text NOT NULL, role_ref text NOT NULL,
 mode text NOT NULL DEFAULT 'review' CHECK(mode IN ('review','auto')),
 mode_rev bigint NOT NULL DEFAULT 1, scope_rev text NOT NULL,
 agent_id text NOT NULL DEFAULT 'tutor',
 scope text NOT NULL DEFAULT 'role' CHECK(scope IN ('role','personal')),
 conversation boolean NOT NULL DEFAULT false, memory_enabled boolean NOT NULL DEFAULT true,
 scene_id text NOT NULL, PRIMARY KEY(app_id,tenant_id,subject_id,eid),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES enrollments
);
CREATE TABLE scene_instances (
 app_id text, tenant_id text, subject_id text, eid text, scene_id text PRIMARY KEY,
 role_ref text NOT NULL, agent_id text NOT NULL, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE TABLE call_grants (
 app_id text, tenant_id text, subject_id text, eid text, call_id text PRIMARY KEY,
 session_hash text NOT NULL REFERENCES sessions ON DELETE CASCADE,
 generation bigint NOT NULL, scope_rev text NOT NULL, ticket_hash text NOT NULL,
 expires_at timestamptz NOT NULL, opened boolean NOT NULL DEFAULT false,
 revoked boolean NOT NULL DEFAULT false, last_seq bigint NOT NULL DEFAULT 0,
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE UNIQUE INDEX one_course_call ON call_grants(app_id,tenant_id,subject_id,eid) WHERE NOT revoked;
CREATE TABLE input_turns (
 app_id text, tenant_id text, subject_id text, eid text, turn_id text PRIMARY KEY,
 call_id text NOT NULL, session_hash text NOT NULL, generation bigint NOT NULL, scope_rev text NOT NULL,
 aid text, delivery text NOT NULL, expected bigint NOT NULL, mode text NOT NULL, mode_rev bigint NOT NULL,
 input_rev bigint NOT NULL, status text NOT NULL, origin text, op text UNIQUE REFERENCES operations,
 transcript_hash text, created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE TABLE lesson_writes (
 app_id text, tenant_id text, subject_id text, eid text, key_hash text, fingerprint text NOT NULL,
 session_hash text NOT NULL REFERENCES sessions ON DELETE CASCADE, scope_rev text NOT NULL, result jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,subject_id,key_hash),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
CREATE TABLE delivery_parts (
 app_id text, tenant_id text, subject_id text, eid text, delivery text, content_rev text, playback_id text, segment bigint,
 played bigint NOT NULL, total bigint NOT NULL, rate bigint NOT NULL, complete boolean NOT NULL,
 PRIMARY KEY(app_id,tenant_id,subject_id,eid,delivery,content_rev,playback_id,segment),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES lesson_sessions
);
