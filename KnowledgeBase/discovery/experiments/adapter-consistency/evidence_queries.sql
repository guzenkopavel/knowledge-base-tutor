-- Standalone decision experiment, using only temporary tables and synthetic values.
-- A claim may have alternative complete sets of evidence. Within one set every member is necessary.
CREATE TEMP TABLE pilot_evidence(claim text, proof text, source text);
INSERT INTO pilot_evidence VALUES
  ('instrument','conversation','june'), ('instrument','form','explicit-form'),
  ('mixed-summary','built-on-both','june'), ('mixed-summary','built-on-both','calendar'),
  ('weekday','calendar','calendar'), ('brief-today','dec4','today');
CREATE TEMP TABLE pilot_intervals(source text PRIMARY KEY, ends_at timestamptz);
INSERT INTO pilot_intervals VALUES ('june',NULL), ('explicit-form',NULL), ('calendar',NULL),
  ('today','2026-12-05T00:00:00+07:00');
CREATE TEMP TABLE pilot_cases(stage int, scope_version int, now_at timestamptz,
                              revoked_sources text[], forbidden_claims text[], expected text[]);
INSERT INTO pilot_cases VALUES
 (1,5,'2026-12-04T23:59:59+07:00','{}','{}','{brief-today,instrument,mixed-summary,weekday}'),
 (2,5,'2026-12-05T00:00:00+07:00','{}','{}','{instrument,mixed-summary,weekday}'),
 (3,6,'2026-12-05T00:01:00+07:00','{june}','{}','{instrument,weekday}'),
 (4,7,'2026-12-05T00:02:00+07:00','{june}','{instrument}','{weekday}');
WITH usable_proofs AS (
    SELECT c.stage, e.claim, e.proof
    FROM pilot_cases c CROSS JOIN pilot_evidence e
    LEFT JOIN pilot_intervals t ON t.source=e.source
    WHERE NOT (e.claim=ANY(c.forbidden_claims))
    GROUP BY c.stage,e.claim,e.proof
    HAVING bool_and(t.source IS NOT NULL AND NOT (e.source=ANY(c.revoked_sources))
                    AND (t.ends_at IS NULL OR c.now_at<t.ends_at))
), results AS (
    SELECT c.stage,c.scope_version,c.expected,
           coalesce(array_agg(DISTINCT p.claim ORDER BY p.claim)
               FILTER (WHERE p.claim IS NOT NULL), '{}'::text[]) AS usable
    FROM pilot_cases c LEFT JOIN usable_proofs p ON p.stage=c.stage
    GROUP BY c.stage,c.scope_version,c.expected
)
SELECT json_build_object('stage',stage,'version',scope_version,'usable',usable,'passed',usable=expected)
FROM results ORDER BY stage;

-- Cleanup acknowledgment after another worker has asked to clean the same document again.
CREATE TEMP SEQUENCE pilot_cleanup_ticket;
CREATE TEMP TABLE pilot_gc(doc text PRIMARY KEY, ticket bigint NOT NULL DEFAULT nextval('pilot_cleanup_ticket'));
INSERT INTO pilot_gc(doc) VALUES ('old-revision');
CREATE TEMP TABLE pilot_in_flight AS SELECT * FROM pilot_gc;
-- The remote call is outside the write transaction. The late retain schedules another cleanup.
INSERT INTO pilot_gc(doc) VALUES ('old-revision')
ON CONFLICT(doc) DO UPDATE SET ticket=excluded.ticket;
DELETE FROM pilot_gc g USING pilot_in_flight old WHERE (g.doc,g.ticket)=(old.doc,old.ticket);
SELECT json_build_object('stage','old_gc_ack','passed',EXISTS(
    SELECT 1 FROM pilot_gc g JOIN pilot_in_flight old USING(doc) WHERE g.ticket>old.ticket));
CREATE TEMP TABLE pilot_second_attempt AS SELECT * FROM pilot_gc;
DELETE FROM pilot_gc g USING pilot_second_attempt a WHERE (g.doc,g.ticket)=(a.doc,a.ticket);
SELECT json_build_object('stage','current_gc_ack','passed',NOT EXISTS(SELECT 1 FROM pilot_gc));
