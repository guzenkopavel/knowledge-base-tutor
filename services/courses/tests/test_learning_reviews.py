"""Real PostgreSQL, native evaluation, two independently signed synthetic principals."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import families, programs
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import (
    executor,
    plan,
    progress,
    publication,
    reviews,
    session,
    work,
)
from services.courses.storage import connect, digest, uid

from .test_learning_session import answer, lab, start

__all__ = ["lab"]


@pytest.mark.usefixtures("lab")
def test_owner_only_confirmation():
    port, owner, eid = start("mobile-appsec")
    answer(
        owner,
        eid,
        {
            "retention": "Ирина снова открывает сохранённый документ.",
            "private": "отдельный фрагмент",
        },
    )
    assert executor.tick(access=port.gateway)
    with connect() as db:
        principals = seed()["actors"]

        def as_actor(name):
            return authorize(db, *owner.scope, principals[name]["subject_id"], 1)

        reviewer = as_actor("teacher")
        other = as_actor("alternate")
        peer = as_actor("peer")

        def read(actor):
            return reviews.records(db, actor)["items"]

        item = read(owner)[0]
        sid = item["submissionId"]
        data = {"submissionId": sid, "decisionRevision": 1}
        version = item["version"]

        def run(actor, action, payload, key=None):
            return session.receipt(
                db,
                actor,
                key or uid(),
                digest([version, action, payload]),
                lambda: reviews.apply(db, actor, eid, version, action, payload),
            )

        version = run(owner, "portfolio", data | {"include": True})["version"]
        assert read(owner)[0]["included"] and not read(peer)
        data.update(criterionId="retention")
        version = run(owner, "appeal", data | {"reason": "Уточните основание"})[
            "version"
        ]
        assert not read(other) and "отдельный фрагмент" not in str(read(reviewer))
        assert read(owner)[0]["decisions"][0]["status"] == "disputed"
        data.update(decisionRevision=2)
        proposal = data | {
            "resolution": "revoke",
            "reason": "Отсутствует подтверждение.",
        }
        with pytest.raises(Failure), db.transaction():
            run(other, "review", proposal)
        with pytest.raises(Failure), db.transaction():
            run(owner, "confirmReview", data)
        version = run(reviewer, "review", proposal)["version"]
        assert read(owner)[0]["decisions"][0]["status"] == "disputed"
        with pytest.raises(Failure), db.transaction():
            run(owner, "confirmReview", data | {"decisionRevision": 1})
        key = uid()
        receipt = run(owner, "confirmReview", data, key)
        assert receipt == run(owner, "confirmReview", data, key)
        final = read(owner)[0]
        assert final["included"] and final["workRevision"] == item["workRevision"]
        assert final["decisions"][0]["status"] == "revoked"
        assert not read(reviewer)
        assert len(progress._read(db, owner)[eid].rows) == 3


@pytest.mark.usefixtures("lab")
def test_partial_revoke_preserves_open_question_and_dependent_reports(monkeypatch):
    from .test_learning_session import action

    now = datetime(2027, 1, 10, 12, tzinfo=UTC)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    read = progress._read
    def timed_read(db, actor):
        return {
            k: replace(r, rows=[row | {"observed": now - timedelta(days=1)} for row in r.rows])
            for k, r in read(db, actor).items()
        }
    monkeypatch.setattr(progress, "datetime", Clock)
    monkeypatch.setattr(progress, "_read", timed_read)

    port, owner, eid = start("physics-intro")
    answer(owner, eid, {"stop": "1–2 с", "distance": "3 м"})
    assert executor.tick(access=port.gateway)
    action(owner, eid, "next")
    action(owner, eid, "start")
    with connect() as db:
        actors = seed()["actors"]
        teacher = authorize(db, *owner.scope, actors["teacher"]["subject_id"], 1)
        alternate = authorize(db, *owner.scope, actors["alternate"]["subject_id"], 1)
        editor = authorize(db, *owner.scope, "author", 1)
        before, _, opened, _ = session.context(db, owner, eid)
        open_state, open_id = before["state"].copy(), opened["id"]
        m = programs()["physics-9"]
        m["edition"] = uid()
        prepared = publication.prepare(m, port, families=families(), capabilities=m["requiredCapabilities"])
        version = db.execute(
            "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
            (*owner.scope, m["course"]),
        ).fetchone()
        edition = publication.publish(db, editor, prepared, expected=version[0] if version else 0,
                                      fingerprint=prepared.fingerprint)
        target = progress.confirm(db, owner, eid, before["version"], edition, teacher.subject,
                                  m["requiredCapabilities"])["id"]
        independent = session.enrollment(db, owner, edition, teacher.subject,
                                         m["requiredCapabilities"])["id"]
    answer(owner, independent, {"stop": "2–4 с", "distance": "10 м", "velocity": "3 м/с; 0 м/с; -2 м/с",
                                "displacement": "2 м", "justification": "Δx/Δt", "mean-speed": "1,67 м/с"})
    assert executor.tick(access=port.gateway)
    action(owner, eid, "changeTeacher", alternate.subject)
    with connect() as db:
        rules = seed()["schedule"]
        def planned():
            return [t for t in plan.reviews(progress._read(db, owner), rules["items"][0], now)]
        def goals():
            report = progress.Progress.model_validate(progress.report(db, owner))
            return {c.enrollmentId: {g.requirementId: g for g in c.goals} for c in report.courses}
        prior = goals()
        original_proof = prior[eid]["motion-path"].criteria[0].history[0]
        independent_proof = prior[independent]["motion-path"].criteria[0].history[0]
        assert all(prior[k]["motion-path"].confirmed for k in (eid, target, independent))
        revoked_key = original_proof.observationId + ":1"
        independent_key = independent_proof.observationId + ":1"
        before_plan = {d for t in planned() for d in t["decisions"]}
        assert {revoked_key, independent_key} <= before_plan
        original = next(x for x in reviews.records(db, owner)["items"] if x["enrollmentId"] == eid)
        # The enrollment now uses another edition. Labels still describe the
        # edition attached to the original attempt.
        intro = programs()["physics-intro"]
        assert all(p["label"] == intro["criteria"][p["id"]]["action"] for p in original["parts"])
        sid = original["submissionId"]
        base = {"submissionId": sid, "criterionId": "distance", "decisionRevision": 1}

        def apply(actor, kind, data, key=None):
            v = work.one(db, "SELECT version FROM learning_enrollments WHERE id=%s", (eid,))["version"]
            return session.receipt(db, actor, key or uid(), digest([kind, data]),
                                   lambda: reviews.apply(db, actor, eid, v, kind, data))

        apply(owner, "appeal", base | {"reason": "Проверить путь"})
        disputed = base | {"decisionRevision": 2}
        with pytest.raises(Failure), db.transaction():
            apply(alternate, "review", disputed | {"reason": "Нет доступа", "resolution": "revoke"})
        reviewer_view = reviews.records(db, teacher)["items"]
        assert len(reviewer_view) == 1 and len(reviewer_view[0]["decisions"]) == 1
        assert reviewer_view[0]["parts"] == [] and reviewer_view[0]["attachments"] == []
        assert reviewer_view[0]["decisions"][0]["history"] == []
        apply(teacher, "review", disputed | {"reason": "Путь не подтверждён", "resolution": "revoke"})
        key = uid()
        receipt = apply(owner, "confirmReview", disputed, key)
        assert receipt == apply(owner, "confirmReview", disputed, key)
        after, _, still_open, _ = session.context(db, owner, eid)
        assert after["state"] == open_state and still_open["id"] == open_id
        report = progress.Progress.model_validate(progress.report(db, owner))
        courses = {c.enrollmentId: {g.requirementId: g for g in c.goals} for c in report.courses}
        assert courses[eid]["motion-observation"].confirmed
        assert not courses[eid]["motion-path"].confirmed and not courses[target]["motion-path"].confirmed
        for k in (eid, target):
            history = courses[k]["motion-path"].criteria[0].history
            assert [p.status for p in history] == ["superseded", "superseded", "revoked"]
            assert not any(p.accepted for p in history)
        assert courses[independent]["motion-path"].confirmed
        assert courses[independent]["motion-path"].criteria[0].history[0].accepted
        after_plan = {d for t in planned() for d in t["decisions"]}
        assert revoked_key not in after_plan and independent_key in after_plan


@pytest.mark.usefixtures("lab")
@pytest.mark.parametrize("manual_change", [False, True])
def test_submitted_authorship_survives_later_work_revision(manual_change):
    port, owner, eid = start("mobile-appsec")
    answer(owner, eid, {"retention": "Первый текст"}, submit=False)
    with connect() as db:
        enrollment, _, attempt, _ = session.context(db, owner, eid)
        ctx = {"attemptId": attempt["id"], "generation": enrollment["generation"]}
        edit = work.propose(db, owner, eid, attempt["id"], enrollment["teacher"],
                            {"part": "retention", "base": 1},
                            "Ирина открывает сохранённый документ.", ["retention"])
        work.show_edit(db, owner, eid, attempt["id"], edit)

        def save(parts, base, edits):
            e, _, _, _ = session.context(db, owner, eid)
            return work.mutate(db, owner, eid, e["version"], uid(), "save", {
                **ctx, "parts": parts, "baseRevision": base, "confirmed": True,
                "input": "text", "attachments": [], "acceptedEditIds": edits,
            })

        original = "Ирина открывает сохранённый документ."
        save({"retention": original}, 1, [edit])
        final = "Ирина сохранит документ и снова откроет его." if manual_change else original
        save({"retention": final}, 2, [])
        e, _, _, _ = session.context(db, owner, eid)
        work.mutate(db, owner, eid, e["version"], uid(), "submit", {
            **ctx, "workRevision": 3, "attachmentIds": [],
        })
    assert executor.tick(access=port.gateway)
    with connect() as db:
        item = next(r for r in reviews.records(db, owner)["items"] if r["enrollmentId"] == eid)
        part = next(p for p in item["parts"] if p["id"] == "retention")
        assert part["author"] == ("learner" if manual_change else "teacher")
        assert part["editId"] == (None if manual_change else edit)
        decision = next(d for d in item["decisions"] if d["part"] == "retention")
        assert decision["collaborative"] == (not manual_change)
