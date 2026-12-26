CREATE TABLE learning_mastery_voice_output_events (
    call_id text NOT NULL REFERENCES learning_mastery_voice_grants(call_id),
    request_id text NOT NULL,
    seq bigint NOT NULL,
    fingerprint text NOT NULL,
    PRIMARY KEY(call_id,request_id,seq)
);
CREATE TABLE learning_mastery_voice_confirmations (
    draft_id text PRIMARY KEY REFERENCES learning_mastery_voice_drafts(id),
    fingerprint text NOT NULL,
    source text NOT NULL CHECK (source IN ('voice_transcript','edited_transcript')),
    confirmed timestamptz NOT NULL DEFAULT now()
);
