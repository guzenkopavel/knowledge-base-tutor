"""AC-08 and AC-39. Windows and obligations are independent of evidence."""

import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from scripts.learning_lab import programs
from services.courses.contracts import Failure
from services.courses.learning import contracts, plan, progress

NOW = datetime(2027, 1, 10, tzinfo=UTC)
RULES = programs.seed()["schedule"]
REVIEW, HOMEWORK = RULES["items"]
PREFS = {
    "timezone": RULES["timezone"],
    "dailyLimit": 60,
    "postponed": [],
    "windows": [{k: v for k, v in w.items() if k != "id"} for w in RULES["windows"]],
}


def record(key):
    return progress.RecordSet({"id": key}, programs.programs()[key], [], 0, {})


def compute(*tasks, prefs=PREFS, now=NOW):
    result = plan.schedule(prefs, tasks, RULES["rest"], now)
    contracts.Schedule(version=0, **prefs, **result)
    return result


def test_shared_review_no_duplicate_and_capacity():
    r = {k: record(k) for k in ("physics-intro", "physics-9")}
    [review] = list(plan.reviews(r, REVIEW, NOW))
    assert set(review["enrollmentIds"]) == set(r)
    work = plan.homework(record("mobile-appsec"), HOMEWORK, None)
    result = compute(review, work)
    assert result["available"] == 60 and result["scheduled"] == 55
    assert result["deficit"] == 0 and not result["conflicts"]
    assert result["items"][0]["start"] == PREFS["windows"][1]["start"]
    assert result["items"][1]["start"] == PREFS["windows"][0]["start"]
    small = compute(review, work, prefs=PREFS | {"windows": PREFS["windows"][:1]})
    assert small["available"] == 20 and small["scheduled"] == 15
    assert small["deficit"] == 35 and "40 мин" in small["conflicts"][0]
    assert not small["items"][0]["start"]
    assert compute(review, work) == result
    assert all(not x.rows for x in r.values())
    postponed = compute(review, work, prefs=PREFS | {"postponed": [review["id"]]})
    assert postponed["scheduled"] == 40
    assert not postponed["items"][1]["start"]
    late = review | {"due": "2026-09-01T10:00:00+03:00"}
    assert len(compute(late)["items"]) == 1
    assert "перенесено" in compute(late)["items"][0]["reason"]


def test_homework_lifecycle_deadline():
    r = record("mobile-appsec")
    draft = plan.homework(r, HOMEWORK, (2, None, None))
    assert draft["state"] == "draft" and draft["minutes"] == 40
    for status in ["queued", "unknown", "sent", "review"]:
        waiting = plan.homework(r, HOMEWORK, (2, "submission", status))
        assert waiting["state"] == "waiting" and compute(waiting)["scheduled"] == 0
    for key in r.manifest["steps"]["homework"]["criteria"]:
        r.rows.append(
            {
                "submission": "submission",
                "criterion": key,
                "revision": 1,
                "latest": 1,
                "observation": key,
                "status": "current",
                "decision": {"level": "complete", "assistance": []},
            }
        )
    done = plan.homework(r, HOMEWORK, (2, "submission", "confirmed"))
    assert done["state"] == "complete" and done["minutes"] == 0
    r.rows[0]["status"] = "disputed"
    assert (
        plan.homework(r, HOMEWORK, (2, "submission", "confirmed"))["state"] == "waiting"
    )
    r.rows[0]["status"] = "revoked"
    correction = plan.homework(r, HOMEWORK, (2, "submission", "confirmed"))
    assert correction["state"] == "correction" and correction["minutes"] == 10
    no_screen = compute(correction, prefs=PREFS | {"windows": PREFS["windows"][:1]})
    assert no_screen["scheduled"] == 0 and no_screen["conflicts"]
    expired = compute(correction, now=NOW + timedelta(days=4))
    assert expired["deficit"] == 10 and not expired["scheduled"]
    assert expired["items"][0]["due"] == HOMEWORK["external_due"]


def test_rest_daily_max_clocks():
    task = plan.homework(record("mobile-appsec"), HOMEWORK, None)
    prefs = deepcopy(PREFS)
    w = prefs["windows"][1]
    w["start"] = "2027-01-11T20:30:00+03:00"
    prefs["windows"] = [w, w]
    result = compute(task, prefs=prefs)
    assert result["available"] == 30 and not result["scheduled"]
    assert compute(task, prefs=prefs | {"dailyLimit": 12})["available"] == 12
    w["start"] = "2027-01-12T19:30:00+03:00"
    assert not compute(task, prefs=prefs)["scheduled"]
    for bad in ("invalid-time", "2027-01-11T10:00:00", "2027-01-11T10:00:01Z"):
        w["start"] = bad
        with pytest.raises(Failure):
            compute(task, prefs=prefs)
    with pytest.raises(Failure):
        compute(task, prefs=PREFS | {"timezone": "not-a-zone"})


@pytest.mark.skipif(os.getenv("LEARNING_LAB_TEST") != "1", reason="Docker lab")
def test_plan_scoped_persistence():
    from scripts.learning_lab.bootstrap import bootstrap
    from services.courses.http.auth import authorize
    from services.courses.learning import publication, session
    from services.courses.storage import connect, uid

    class Port:
        review = staticmethod(programs.supports)

    env = os.environ.copy()
    try:
        bootstrap("progress-tests")
        actors = programs.seed()["actors"]
        with connect() as db:
            tenant = actors["learner"]["tenant_id"]
            student = uid()
            db.execute(
                "INSERT INTO accounts(app_id,tenant_id,subject_id,grants) VALUES('a',%s,%s,'{learn}')",
                (tenant, student),
            )
            actor = authorize(db, "a", tenant, student, 1)
            editor = authorize(db, "a", tenant, "author", 1)
            peer = authorize(db, "a", tenant, actors["peer"]["subject_id"], 1)
            for m in programs.programs().values():
                m["edition"] = uid()
                old = db.execute(
                    "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                    (*actor.scope, m["course"]),
                ).fetchone()
                caps = m["requiredCapabilities"]
                draft = publication.prepare(
                    m, Port(), families=programs.families(), capabilities=caps
                )
                eid = publication.publish(
                    db,
                    editor,
                    draft,
                    expected=old[0] if old else 0,
                    fingerprint=draft.fingerprint,
                )
                session.enrollment(
                    db, actor, eid, actors["teacher"]["subject_id"], caps
                )
            small = PREFS | {"windows": PREFS["windows"][:1]}
            start = plan.report(db, actor, programs)
            assert len(start["items"]) == 2 and not start["version"]
            assert plan.save(db, actor, small, 0, programs)["version"] == 1
            reduced = plan.report(db, actor, programs)
            assert reduced["windows"] == small["windows"]
            with pytest.raises(Failure):
                plan.save(db, actor, PREFS, 0, programs)
            assert plan.report(db, peer, programs)["version"] == 0
            assert plan.save(db, actor, PREFS, 1, programs)["version"] == 2
            assert plan.report(db, actor, programs)["items"] == start["items"]
            assert progress.report(db, actor)["independentWorks"] == 0
    finally:
        os.environ.clear()
        os.environ.update(env)


def test_revision_removes_only_dependent_review_bases():
    from services.courses.tests.test_learning_progress import observation

    r = record("physics-intro")
    t = record("physics-9")
    now = datetime(2027, 1, 11, tzinfo=UTC)
    original = observation(r.manifest, "diagnostic", "distance", observed=now)
    original["id"] = r.enrollment["id"]
    r.rows.append(original)
    r.enrollment["edition_id"] = "intro-v2"
    t.previous.update(
        previous=r.enrollment["id"],
        edition="intro-v2",
        observations=[original["observation"]],
    )
    data = {r.enrollment["id"]: r, t.enrollment["id"]: t}
    [first] = list(plan.reviews(data, REVIEW, now))
    assert first["decisions"] == ["diagnostic-distance:1"]
    assert first["due"] == (now + timedelta(days=90)).isoformat()
    original["latest"] = 2
    r.rows.append(original | {"revision": 2, "status": "revoked"})
    [revised] = list(plan.reviews(data, REVIEW, now))
    assert not revised["due"] and not revised["decisions"]
    assert revised["id"] == first["id"]
    assert not compute(revised, now=now + timedelta(days=180))["scheduled"]
