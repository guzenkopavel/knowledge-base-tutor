-- Only final input and explicit form text are indexed here. Generated output is
-- indexed separately only after its delivered prefix can be proven.
CREATE INDEX memory_event_revisions_russian_fts ON memory_event_revisions USING gin
  (to_tsvector('russian'::regconfig,
    CASE WHEN event ? 'inline' THEN coalesce(event->'inline'->>'text','')
         WHEN event->'data'->>'kind'='message' AND event->'data'->>'stage'='final_input'
           THEN coalesce(event->'data'->>'text','') ELSE '' END));
