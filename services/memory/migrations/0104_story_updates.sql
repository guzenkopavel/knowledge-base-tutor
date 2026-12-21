-- A story is anchored to a verified utterance. Its properties have independent evidence.
CREATE TABLE memory_story_inputs (
    source_id text NOT NULL REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    source_rev integer NOT NULL CHECK (source_rev > 0),
    app_id text NOT NULL,
    tenant_id text NOT NULL,
    user_id text NOT NULL,
    persona_id text NOT NULL,
    channel text NOT NULL,
    branch text NOT NULL,
    version integer NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'processed', 'retired')),
    lease_until timestamptz NOT NULL DEFAULT '-infinity',
    lease text,
    PRIMARY KEY (source_id,source_rev)
);
CREATE INDEX memory_story_pending ON memory_story_inputs
  (app_id,tenant_id,user_id,persona_id,channel,branch,version) WHERE status='pending';

CREATE TABLE memory_stories (
    story_id text PRIMARY KEY REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    anchor_rev integer NOT NULL CHECK (anchor_rev > 0),
    title text NOT NULL CHECK (char_length(title) BETWEEN 1 AND 80),
    revision integer NOT NULL DEFAULT 1 CHECK (revision > 0)
);

CREATE TABLE memory_story_changes (
    story_id text NOT NULL REFERENCES memory_stories(story_id) ON DELETE CASCADE,
    source_id text NOT NULL REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    source_rev integer NOT NULL CHECK (source_rev > 0),
    property text NOT NULL CHECK (property IN (
      'participation', 'impression', 'expected_result', 'result_received', 'result',
      'schedule', 'cancelled', 'initiative'
    )),
    value text NOT NULL CHECK (char_length(value) BETWEEN 1 AND 160),
    quote text NOT NULL CHECK (char_length(quote) BETWEEN 1 AND 500),
    revision integer NOT NULL CHECK (revision > 0),
    question_id text REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    question_rev integer,
    delivery_id text REFERENCES memory_event_sources(service_id) ON DELETE CASCADE,
    delivery_rev integer,
    PRIMARY KEY (story_id,source_id,source_rev,property)
);
CREATE INDEX memory_story_changes_current ON memory_story_changes(story_id, revision DESC);
