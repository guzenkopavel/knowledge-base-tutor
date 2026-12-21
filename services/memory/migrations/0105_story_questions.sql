CREATE TABLE memory_story_questions (
    attempt_id text PRIMARY KEY,
    story_id text NOT NULL REFERENCES memory_stories(story_id) ON DELETE CASCADE,
    story_rev integer NOT NULL,
    session_id text NOT NULL REFERENCES memory_sessions(session_id) ON DELETE CASCADE,
    turn_id text NOT NULL,
    goal text NOT NULL CHECK (goal IN ('participation', 'result')),
    state text NOT NULL CHECK (state IN ('held', 'issued', 'delivered')),
    expires_at timestamptz NOT NULL,
    question_text text NOT NULL,
    question_id text REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    question_rev integer,
    delivery_id text REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    delivery_rev integer,
    delivery_at timestamptz,
    UNIQUE (story_id,goal),
    UNIQUE (session_id)
);

CREATE TABLE memory_story_replies (
    attempt_id text PRIMARY KEY REFERENCES memory_story_questions(attempt_id) ON DELETE CASCADE,
    source_id text NOT NULL,
    source_rev integer NOT NULL,
    UNIQUE (source_id,source_rev),
    FOREIGN KEY (source_id,source_rev) REFERENCES memory_story_inputs (source_id,source_rev) ON DELETE CASCADE
);
