"""Read-only journal / Hindsight / Profile cross-check for a completed synthetic pilot."""

import os
import re
import time

from faults import db
from scenarios import uid, verify

if __name__ == "__main__":
    assert re.fullmatch("mv[a-f0-9]{15}", uid)
    app = os.getenv("COURSE_TEST_APP", "a")
    with db("memory") as md, db("user_profile") as pd:
        until = time.monotonic() + 1500
        while True:
            states = md.execute(
                """SELECT r.status,x.status,EXTRACT(epoch FROM (x.updated_at-r.created_at))::float
                FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
                LEFT JOIN memory_profile_extraction_jobs x USING(window_id)
                WHERE w.app_id=%s AND w.user_id=%s ORDER BY r.created_at""",
                (app, uid),
            ).fetchall()
            if len(states) == 5 and all(
                s == "summarized" and p == "done" for s, p, _ in states
            ):
                break
            if time.monotonic() >= until:
                raise TimeoutError("consolidation did not complete")
            time.sleep(5)
        print(
            "queue to profile, seconds", [round(elapsed, 3) for _, _, elapsed in states]
        )
        rows = md.execute(
            """SELECT COUNT(DISTINCT s.service_id),COUNT(DISTINCT j.job_id)
        FROM memory_event_sources s LEFT JOIN memory_engine_jobs j ON j.source_id=s.service_id AND j.status='published'
        WHERE s.app_id=%s AND s.user_id=%s""",
            (app, uid),
        ).fetchone()
        print("journal, indexed", rows)
        assert rows == (54, 21)
        actions, receipts = md.execute(
            """SELECT count(distinct a.source_id),count(distinct p.owner_key)
            FROM memory_engine_windows w LEFT JOIN memory_agent_actions a USING(window_id)
            LEFT JOIN memory_window_supersessions p ON p.window_id=w.window_id AND p.completed
            WHERE w.app_id=%s AND w.user_id=%s""",
            (app, uid),
        ).fetchone()
        print("actions, replacements", actions, receipts)
        assert actions >= 2
        current = pd.execute(
            """SELECT r.fact->>'value',r.state FROM user_profile_claims c
                JOIN user_profile_claim_revisions r USING(claim_id) WHERE c.app_id=%s AND c.user_id=%s
                AND c.current_revision=r.revision AND r.fact->>'field'='music.instrument'""",
            (app, uid),
        ).fetchall()
        assert any("альт" in v and status == "active" for v, status in current)
        assert not any("скрипк" in v and status != "rejected" for v, status in current)
    verify()
    print("current owner and cross-service evidence PASS")
