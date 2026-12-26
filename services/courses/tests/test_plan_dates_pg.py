"""AC-122: real ledger and planner, with a projected native review clock."""

# ruff: noqa: F811
import json
import os
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.engine.deeptutor.mastery import MasteryAdapter, _native_schedule
from services.courses.http.auth import authorize
from services.courses.learning import (
    mastery,
    mastery_guard,
    plan,
    progress,
    session,
    work,
)
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_four_dates_refresh_and_reschedule(library_lab, monkeypatch):
    root = Path.home() / ".local/share/persea-deeptutor"
    if not (root / "venv/bin/python").exists():
        pytest.skip("Pinned DeepTutor runtime is unavailable")
    # Exercise native policy and review projection without a model or live topic.
    script = """
import json
from datetime import datetime
from deeptutor.learning import policy
from deeptutor.learning.models import KnowledgePoint, KnowledgeType, LearningModule, LearningProgress, RepetitionState, ReviewTask
from deeptutor.api.routers.mastery_path import _review_queue
def stamp(day, hour=10):
    return datetime.fromisoformat(f'2030-01-{day:02d}T{hour:02d}:00:00+00:00').timestamp()
kp = KnowledgePoint(id='p', name='Path', type=KnowledgeType.MEMORY, module_id='m')
p = LearningProgress(book_id='b', modules=[LearningModule(id='m', name='M', order=0, knowledge_points=[kp])])
p.knowledge_types['p'] = KnowledgeType.MEMORY
p.mastery_levels['p'] = 0.95
p.review_queue = [ReviewTask(id='r', knowledge_point_id='p', knowledge_type=KnowledgeType.MEMORY,
    due_at=stamp(2), priority=1, state=RepetitionState(next_review_at=stamp(2)))]
def read(now):
    return {'path_revision': 1, 'next': policy.next_objective(p, now=now).to_dict(), 'reviews': _review_queue(p, now=now)}
out = [read(stamp(1)), read(stamp(2)+1)]
p.review_queue[0].due_at = stamp(4, 12)
out.append(read(stamp(4)))
p.review_queue = []
out.extend([read(stamp(4)), read(stamp(4))])
p.review_queue = [ReviewTask(id='r', knowledge_point_id='p', knowledge_type=KnowledgeType.MEMORY,
    due_at=stamp(4, 12), priority=1, state=RepetitionState(next_review_at=stamp(4, 12)))]
out.append(read(stamp(4)))
print(json.dumps(out))
"""
    result = subprocess.run([str(root / "venv/bin/python"), "-B", "-c", script],
        env={**os.environ, "PYTHONPATH": str(root / "src")}, capture_output=True,
        text=True, check=True, timeout=30)
    schedules = [_native_schedule("binding", topic, {"p"}, {"m"})
                 for topic in json.loads(result.stdout)]
    assert not schedules[0]["reviews"][0]["due"] and schedules[1]["reviews"][0]["due"]
    assert schedules[0]["reviews"][0]["id"] == schedules[2]["reviews"][0]["id"] == schedules[5]["reviews"][0]["id"]
    assert not schedules[3]["reviews"] and not schedules[4]["reviews"]

    manifest = programs.mastery_programs()["physics-intro"]
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    actor_info = lab_actors()
    with connect() as db:
        actor = authorize(db, actor_info["learner"]["app_id"], actor_info["learner"]["tenant_id"],
                          actor_info["learner"]["subject_id"], 1)
        e = session.enrollment(db, actor, library_lab, actor_info["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, actor, e["id"])
        db.execute("UPDATE learning_mastery_commands SET status='confirmed' WHERE binding=%s AND kind='create'",
                   (binding["id"],))
        step = manifest["steps"]["probe"]
        attempt = work.begin(db, e, step="probe", variant=step["variant"]["id"],
            revision=step["variant"]["revision"], family="F2", mode=step["mode"],
            subject=step["type"], evaluation_ref=step["placements"][0],
            criteria={"distance": 1}, context={"method": step["method"],
                "recommended": step["placements"], "view": step["view"]})
        _, revision = work.save(db, work.one(db, "SELECT * FROM learning_attempts WHERE id=%s", (attempt,)),
            {"baseRevision": 0, "parts": {"distance": "10 м"}, "attachments": [], "input": "text",
             "confirmed": True, "acceptedEditIds": []})
        db.execute("UPDATE learning_attempts SET closed=true WHERE id=%s", (attempt,))
        op = uid()
        mastery._store_receipt(db, actor, uid(), uid(), op, e["version"], "confirmed", e["id"])
        sub, obs = uid(), uid()
        observed = datetime(2030, 1, 7, tzinfo=UTC) - timedelta(days=90)
        db.execute("""INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions,created)
            VALUES(%s,%s,%s,%s,'{}',%s)""", (sub, attempt, revision, op, observed))
        db.execute("""INSERT INTO learning_observations(id,submission,criterion,revision,observation)
            VALUES(%s,%s,'distance',1,'{}')""", (obs, sub))
        db.execute("""INSERT INTO decision_revisions(observation,revision,decision,status,reason)
            VALUES(%s,1,%s,'current','Путь подтверждён')""",
            (obs, Jsonb({"level": "complete", "uncertain": False, "assistance": []})))
        point = schedules[0]["reviews"][0]["point_id"]
        snapshot = {"state": {"map": [{"knowledge_points": [{"id": point, "client_ref": "measure"}]}]}}
        db.execute("""UPDATE learning_mastery_bindings SET snapshot=%s,status='ready' WHERE id=%s""",
                   (Jsonb(snapshot), binding["id"]))
        db.execute("UPDATE learning_enrollments SET stage='complete' WHERE id=%s", (e["id"],))

    rules = programs.seed()["schedule"]
    rules["timezone"] = "UTC"
    rules["windows"] = [{"start": f"2030-01-{day:02d}T{hour:02d}:00:00+00:00",
                         "minutes": 20, "modes": ["voice"]} for day, hour in [(3, 10), (4, 10), (4, 12)]]
    next(r for r in rules["items"] if r["id"] == "review")["deadlines"] = {
        "physics-intro": {"measure": "2030-01-05T10:00:00+00:00"}}
    proxy = SimpleNamespace(seed=lambda: {"schedule": rules})
    clock = [datetime(2030, 1, 1, tzinfo=UTC)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz)

    monkeypatch.setattr(plan, "datetime", Clock)
    monkeypatch.setattr(mastery_guard, "read_guard", lambda *_: SimpleNamespace(check=lambda *_: None))
    current = [schedules[0]]
    monkeypatch.setattr(MasteryAdapter, "read_schedule", lambda *_: current[0])

    def report():
        fresh = plan.refresh_native(actor)
        with connect() as db:
            result = plan.report(db, actor, proxy, fresh)
            scores = progress._read(db, actor)
            goals = progress.score(scores[e["id"]].manifest, progress._sources(scores, scores[e["id"]]), clock[0])
            assert next(g for g in goals if g.requirementId == "motion-path").confirmed
            return result

    first = report()["items"][0]
    assert first["nativeReviewAt"].startswith("2030-01-02")
    assert first["nativeReviewIds"] == [schedules[0]["reviews"][0]["id"]]
    assert first["start"].startswith("2030-01-03")
    assert first["deadlineAt"].startswith("2030-01-05")
    assert first["decisionExpiresAt"].startswith("2030-01-07")
    current[0] = schedules[1]
    clock[0] = datetime(2030, 1, 2, 11, tzinfo=UTC)
    assert report()["items"][0]["id"] == first["id"]
    # Move only the personal window, leaving all three obligations unchanged.
    with connect() as db:
        plan.save(db, actor, {"timezone": "UTC", "dailyLimit": 60, "postponed": [],
            "windows": [{k: w[k] for k in ("start", "minutes", "modes")} for w in rules["windows"][1:]]},
            0, proxy)
    moved = report()["items"][0]
    assert moved["start"].startswith("2030-01-04T10")
    for k in ("nativeReviewAt", "deadlineAt", "decisionExpiresAt"):
        assert moved[k] == first[k]
    current[0] = schedules[2]
    clock[0] = datetime(2030, 1, 4, 11, tzinfo=UTC)
    assert report()["items"][0]["nativeReviewAt"].startswith("2030-01-04T12")
    current[0] = schedules[3]
    assert report()["items"] == []
    current[0] = schedules[4]
    assert report()["items"] == []
    current[0] = schedules[5]
    returned = report()["items"][0]
    assert returned["id"] != first["id"] and returned["start"].startswith("2030-01-04T12")
    assert returned["nativeReviewIds"] == first["nativeReviewIds"]
    assert returned["nativeReviewAt"].startswith("2030-01-04T12")
    assert returned["deadlineAt"] == first["deadlineAt"]
    assert returned["decisionExpiresAt"] == first["decisionExpiresAt"]
