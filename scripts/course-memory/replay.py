"""Repeat a completed local consolidation after simulated loss of the last ACK."""

import os
import re
import time

from faults import db

from services.courses.companion_client import Companion


def replay(uid):
    assert re.fullmatch("case[a-f0-9]{15}|mv[a-f0-9]{15}", uid)
    app = "a" if uid.startswith("case") else "reverse"
    with db("memory") as md, db("user_profile") as owner:

        def versions():
            return owner.execute(
                """SELECT claim_id,revision,state,profile_version FROM user_profile_claims
                JOIN user_profile_claim_revisions USING(claim_id)
                WHERE app_id=%s AND user_id=%s ORDER BY profile_version""",
                (app, uid),
            ).fetchall()

        before = versions()
        assert len(before) >= 2
        rows = md.execute(
            """SELECT j.window_id FROM memory_profile_extraction_jobs j
               JOIN memory_engine_windows w USING(window_id)
               JOIN memory_window_review_receipts r USING(window_id)
               WHERE w.app_id=%s AND w.user_id=%s AND j.status='done'
                 AND EXISTS (SELECT 1 FROM memory_profile_extraction_items i
                            WHERE i.window_id=w.window_id AND i.receipt IS NOT NULL)""",
            (app, uid),
        ).fetchall()
        assert len(rows) >= 2
        for (wid,) in rows:
            assert md.execute(
                """UPDATE memory_profile_extraction_jobs SET status='delivering',next_attempt=clock_timestamp()
                   WHERE window_id=%s AND status='done' RETURNING window_id""",
                (wid,),
            ).fetchone()
            deadline = time.monotonic() + 300
            while time.monotonic() < deadline:
                if md.execute(
                    "SELECT status FROM memory_profile_extraction_jobs WHERE window_id=%s",
                    (wid,),
                ).fetchone() == ("done",):
                    break
                time.sleep(1)
            else:
                raise TimeoutError("delivery acknowledgment")
            assert versions() == before
        print(
            "replay PASS",
            uid,
            len(rows),
            "receipts",
            len(before),
            "unchanged revisions",
        )
        c = Companion(app, "demo", uid, session="after-replay")
        p = c.context("На чём я играю?", 1024)
        assert c.valid(p["packet_id"])
        if app == "reverse":
            assert "скрипк" not in str(p)
            assert any(v["value"] == "альте" for v in p["facts"])
            assert any("два" in v["value"] for v in p["facts"])
            assert p["commitments"][0]["fulfilled"] == 2
        else:
            assert "music.instrument" in p["disputed"]
            assert not any(v["field"] == "music.instrument" for v in p["facts"])
        print("packet PASS")


if __name__ == "__main__":
    replay(os.environ["COURSE_TEST_UID"])
