ALTER TABLE call_grants ADD COLUMN protocol text NOT NULL DEFAULT 'course.v1'
 CHECK (protocol IN ('course.v1','course.v2'));

-- A verdict and its operation must belong to the same attempt revision.
ALTER TABLE verdicts ADD UNIQUE (app_id,tenant_id,subject_id,eid,aid,revision,op);
CREATE TABLE course_feedback_deliveries (
 app_id text NOT NULL, tenant_id text NOT NULL, subject_id text NOT NULL, eid text NOT NULL,
 delivery_id text PRIMARY KEY, attempt_id text NOT NULL, result_rev integer NOT NULL,
 operation_id text NOT NULL, locale text NOT NULL CHECK (locale IN ('en','ru')),
 render_rev text NOT NULL, content_rev text NOT NULL,
 parts_json jsonb NOT NULL CHECK (jsonb_typeof(parts_json)='array' AND jsonb_array_length(parts_json)>0),
 created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 FOREIGN KEY(app_id,tenant_id,subject_id,eid,attempt_id,result_rev,operation_id)
   REFERENCES verdicts(app_id,tenant_id,subject_id,eid,aid,revision,op) ON DELETE CASCADE,
 UNIQUE(app_id,tenant_id,subject_id,eid,attempt_id,result_rev,locale,render_rev)
);

CREATE TABLE course_playback_requests (
 call_id text REFERENCES call_grants ON DELETE CASCADE,
 request_id text, playback_id text NOT NULL, delivery_id text NOT NULL, content_rev text NOT NULL,
 last_seq bigint NOT NULL DEFAULT 0 CHECK (last_seq>=0), terminal boolean NOT NULL DEFAULT false,
 PRIMARY KEY(call_id,request_id), UNIQUE(call_id,playback_id)
);
