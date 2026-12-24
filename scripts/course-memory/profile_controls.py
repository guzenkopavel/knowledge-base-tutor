"""Positive and conflicting statements by fresh pilot owners. No manual profile write."""

import os
import re
import time
import uuid
from datetime import UTC, datetime

from faults import db

from services.courses.companion_client import Companion, CompanionError


def send(uid, series, statement):
    c = Companion("a", "demo", uid, session=str(series))
    for i, text in enumerate(
        [
            statement,
            "Поговорим о хобби.",
            "Как описать занятия музыкой?",
            "Какие времена использовать?",
        ]
    ):
        key = f"{series}.{i}"
        c.write(key, key, "user", text, datetime.now(UTC).isoformat())


def trial(uid, addition):
    send(uid, 2, "Я также играю на гитаре." if addition else "Я играю на гитаре.")
    check(uid, addition, "next")


def check(uid, addition, session):
    c = Companion("a", "demo", uid, session=session)
    for attempt in range(4):
        try:
            p = c.context("На каком инструменте я играю?")
            if c.valid(p["packet_id"]):
                break
        except CompanionError as error:
            if error.status != 409 and not error.retryable:
                raise
        time.sleep(1 + attempt)
    else:
        raise RuntimeError("read barrier not settled")
    if addition:
        assert {v["value"] for v in p["facts"] if v["field"] == "music.instrument"} == {
            "флейте",
            "гитаре",
        }
    else:
        assert "music.instrument" in p["disputed"]
        assert not any(v["field"] == "music.instrument" for v in p["facts"])
    print(session, uid, addition)


if __name__ == "__main__":
    with db("memory") as md, db("user_profile") as pd:
        if os.environ.get("COURSE_CONTROL_UIDS"):
            users = os.environ["COURSE_CONTROL_UIDS"].split(",")
            assert len(users) == 2 and all(
                re.fullmatch(r"case[a-f0-9]{15}", u) for u in users
            )
        else:
            users = ["case" + uuid.uuid4().hex[:15] for _ in range(2)]
            for uid in users:
                send(uid, 1, "Я играю на флейте.")
            deadline = time.monotonic() + 1400
            while time.monotonic() < deadline:
                if pd.execute(
                    """select count(distinct c.user_id) from user_profile_claims c
                    join user_profile_claim_revisions r using(claim_id)
                    where c.user_id=any(%s) and c.current_revision=r.revision
                    and r.fact->>'field'='music.instrument' and r.state='active'
                    and r.fact->>'value' like '%%флейт%%'""",
                    (users,),
                ).fetchone() == (2,):
                    break
                time.sleep(3)
            else:
                raise TimeoutError("initial owner evidence")
            print("initial owner facts", users)
            trial(users[0], True)
            trial(users[1], False)
        deadline = time.monotonic() + 1400
        while time.monotonic() < deadline:
            if md.execute(
                """select count(*) from memory_profile_extraction_jobs j join memory_engine_windows w using(window_id)
            where w.user_id=any(%s) and j.status='done'""",
                (users,),
            ).fetchone() == (4,):
                break
            time.sleep(3)
        else:
            raise TimeoutError("profile")
        for uid in users:
            rows = pd.execute(
                """select r.state,r.revision from user_profile_claims c join user_profile_claim_revisions r using(claim_id)
            where c.user_id=%s and c.current_revision=r.revision and r.fact->>'field'='music.instrument'""",
                (uid,),
            ).fetchall()
            print("owner", uid, rows)
            assert len(rows) == 2 and all(r[0] != "rejected" for r in rows)
            assert md.execute(
                """select count(distinct w.window_id) from memory_engine_windows w
                   join memory_profile_extraction_items i using(window_id)
                   join memory_event_sources s on s.service_id=i.source_id
                   where w.app_id='a' and w.user_id=%s and i.receipt is not null
                     and i.field='music.instrument' and s.revoked_at is null""",
                (uid,),
            ).fetchone() == (2,)
            check(uid, uid == users[0], "after")
        print("two additions and unresolved dispute PASS")
