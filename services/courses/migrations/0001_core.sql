CREATE TABLE accounts (
 app_id text, tenant_id text, subject_id text, grants text[] NOT NULL, revision bigint NOT NULL DEFAULT 1,
 revoked boolean NOT NULL DEFAULT false, login_hash text UNIQUE,
 PRIMARY KEY(app_id,tenant_id,subject_id),
 FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants
);
CREATE TABLE sessions (
 session_hash text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
 revision bigint NOT NULL, expires timestamptz NOT NULL,
 FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);
CREATE TABLE drafts (
 app_id text, tenant_id text, subject_id text, digest text, manifest jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,subject_id,digest),
 FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts
);
CREATE TABLE editions (
 app_id text, tenant_id text, edition_id text, course text NOT NULL, revision text NOT NULL,
 digest text NOT NULL, manifest jsonb NOT NULL, published_at timestamptz DEFAULT now(),
 PRIMARY KEY(app_id,tenant_id,edition_id), UNIQUE(app_id,tenant_id,course,revision),
 FOREIGN KEY(app_id,tenant_id) REFERENCES application_tenants
);
CREATE FUNCTION immutable_edition() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'immutable edition'; END $$;
CREATE TRIGGER no_edit BEFORE UPDATE OR DELETE ON editions FOR EACH ROW EXECUTE FUNCTION immutable_edition();
CREATE TABLE courses (
 app_id text, tenant_id text, course text, edition_id text NOT NULL, version bigint NOT NULL,
 PRIMARY KEY(app_id,tenant_id,course),
 FOREIGN KEY(app_id,tenant_id,edition_id) REFERENCES editions
);
CREATE TABLE materials (
 app_id text, tenant_id text, edition_id text, source text, revoked boolean NOT NULL DEFAULT false,
 revision bigint DEFAULT 1, digest text NOT NULL,
 PRIMARY KEY(app_id,tenant_id,edition_id,source),
 FOREIGN KEY(app_id,tenant_id,edition_id) REFERENCES editions
);
-- Immutable activities, transitions and criteria are embedded in the edition.
CREATE TABLE enrollments (
 app_id text, tenant_id text, subject_id text, eid text, edition_id text NOT NULL,
 version bigint NOT NULL DEFAULT 0, generation bigint NOT NULL DEFAULT 1,
 doc jsonb NOT NULL, PRIMARY KEY(app_id,tenant_id,subject_id,eid),
 UNIQUE(app_id,tenant_id,subject_id,edition_id),
 FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts,
 FOREIGN KEY(app_id,tenant_id,edition_id) REFERENCES editions
);
CREATE TABLE bindings (
 app_id text, tenant_id text, subject_id text, eid text, generation bigint, adapter text NOT NULL,
 active boolean NOT NULL, cleanup text,
 PRIMARY KEY(app_id,tenant_id,subject_id,eid,generation),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES enrollments
);
CREATE UNIQUE INDEX current_binding ON bindings(app_id,tenant_id,subject_id,eid) WHERE active;
CREATE TABLE operations (
 op text PRIMARY KEY, app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL,
 key_hash text NOT NULL, fingerprint text NOT NULL, grant_name text NOT NULL, actor_rev bigint NOT NULL,
 eid text, generation bigint, expected bigint, state text NOT NULL, receipt jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(app_id,tenant_id,subject_id,key_hash),
 UNIQUE(app_id,tenant_id,subject_id,eid,op),
 FOREIGN KEY(app_id,tenant_id,subject_id) REFERENCES accounts,
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES enrollments
);
CREATE TABLE evidence (
 op text PRIMARY KEY REFERENCES operations, payload jsonb NOT NULL, proof jsonb,
 expires timestamptz NOT NULL DEFAULT now()+interval '7 days'
);
CREATE TABLE outbox (
 op text PRIMARY KEY REFERENCES operations, action text NOT NULL, lease text,
 tries integer NOT NULL DEFAULT 0, available timestamptz DEFAULT now()
);
CREATE TABLE inbox (op text PRIMARY KEY REFERENCES operations, revision text NOT NULL);
CREATE TABLE events (
 app_id text, tenant_id text, subject_id text, eid text, seq bigint, generation bigint NOT NULL,
 kind text NOT NULL, op text NOT NULL, recorded_at timestamptz DEFAULT now(),
 PRIMARY KEY(app_id,tenant_id,subject_id,eid,seq),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid,op) REFERENCES operations(app_id,tenant_id,subject_id,eid,op)
);
CREATE TABLE attempts (
 app_id text, tenant_id text, subject_id text, eid text, aid text, activity text NOT NULL,
 state text NOT NULL, details jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,subject_id,eid,aid),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES enrollments
);
CREATE UNIQUE INDEX open_attempt ON attempts(app_id,tenant_id,subject_id,eid)
 WHERE state NOT IN ('confirmed','skipped','invalidated','replaced','rejected');
CREATE TABLE deliveries (
 app_id text, tenant_id text, subject_id text, eid text, aid text, delivery text,
 kind text NOT NULL, digest text NOT NULL, ack text, issued_at timestamptz DEFAULT now(), ack_at timestamptz,
 PRIMARY KEY(app_id,tenant_id,subject_id,eid,aid,delivery),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid,aid) REFERENCES attempts
);
CREATE TABLE verdicts (
 app_id text, tenant_id text, subject_id text, eid text, aid text, revision integer, op text UNIQUE NOT NULL,
 result jsonb NOT NULL, PRIMARY KEY(app_id,tenant_id,subject_id,eid,aid,revision),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid,aid) REFERENCES attempts,
 FOREIGN KEY(app_id,tenant_id,subject_id,eid,op) REFERENCES operations(app_id,tenant_id,subject_id,eid,op)
);
CREATE TABLE transfers (
 app_id text, tenant_id text, subject_id text, eid text, tid text, state text NOT NULL, doc jsonb NOT NULL,
 PRIMARY KEY(app_id,tenant_id,subject_id,tid),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid) REFERENCES enrollments
);
CREATE UNIQUE INDEX active_transfer ON transfers(app_id,tenant_id,subject_id,eid)
 WHERE state NOT IN ('committed','cancelled','rolled_back');
