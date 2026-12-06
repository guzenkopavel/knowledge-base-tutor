-- Speaker authority is separate from the right to access a contact.
CREATE TABLE memory_speaker_grants (
    app_id text NOT NULL, tenant_id text NOT NULL, principal text NOT NULL,
    user_id text NOT NULL, persona_id text NOT NULL, channel text NOT NULL, audience text NOT NULL,
    scene_key text NOT NULL, branch text NOT NULL,
    role text NOT NULL CHECK (role IN ('user','persona','agent','tool','importer')),
    speaker text NOT NULL,
    PRIMARY KEY (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker),
    FOREIGN KEY (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
      REFERENCES memory_scope_grants
        (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch)
      ON DELETE CASCADE
);
CREATE TABLE memory_turns (
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    turn_id text NOT NULL,
    closed boolean NOT NULL DEFAULT false,
    PRIMARY KEY (session_id,turn_id)
);
CREATE TABLE memory_tool_calls (
    session_id text NOT NULL, turn_id text NOT NULL, call_id text NOT NULL,
    completed boolean NOT NULL DEFAULT false,
    PRIMARY KEY (session_id,call_id),
    FOREIGN KEY (session_id,turn_id) REFERENCES memory_turns(session_id,turn_id)
);
CREATE TABLE memory_attestations (
    session_id text NOT NULL REFERENCES memory_sessions(session_id),
    principal text NOT NULL, stream text NOT NULL,
    from_seq integer NOT NULL CHECK (from_seq > 0), through_seq integer NOT NULL CHECK (through_seq >= from_seq),
    event_source_id text NOT NULL REFERENCES memory_event_sources(service_id),
    PRIMARY KEY (session_id,principal,stream,from_seq,through_seq,event_source_id)
);
