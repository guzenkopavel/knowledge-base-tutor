"""Transfer, diagnostic comparisons and revision-aware sufficiency."""

import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest

from scripts.learning_lab.fixtures import seed
from scripts.learning_lab.programs import families, programs
from services.courses.contracts import Failure
from services.courses.learning import progress
from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.curriculum import bindings

NOW = datetime(2027, 1, 1, tzinfo=UTC)


def observation(manifest, key, criterion, **changes):
    step = manifest["steps"][key]
    return {
        "id": "source",
        "attempt": key,
        "criterion": criterion,
        "criterion_revision": manifest["criteria"][criterion]["criterion"]["revision"],
        "step": key,
        "variant": step["variant"]["id"],
        "variant_revision": 1,
        "family": families()[step["variant"]["id"]],
        "mode": step["mode"],
        "context": {
            "method": step["method"],
            "recommended": step["placements"],
            "view": step["view"],
        },
        "shown": [step["placements"][0]],
        "observed": NOW - timedelta(hours=1),
        "submission": "submission-" + key,
        "observation": key + "-" + criterion,
        "revision": 1,
        "latest": 1,
        "status": "current",
        "reason": "Учебное решение",
        "exposure": 1,
        "decision": {"assistance": [], "level": "complete", "uncertain": False},
    } | changes


def evaluate(m, *rows, target=None):
    data = progress.RecordSet({}, m, list(rows), 0, {})
    return progress.score(target or m, [(data, None)], NOW)


def test_same_data_two_requirement_policies():
    for revision in [1, 2]:
        m = programs()["mobile-appsec"]
        m.update(bindings("mobile-appsec", revision))
        a = observation(m, "proposal", "authorship")
        j = observation(m, "proposal", "justification")
        helped = deepcopy(j)
        helped["decision"]["assistance"] = ["hint"]
        first = evaluate(m, a, helped)[-1]
        assert not first.confirmed and first.criteria[0].confirmed
        assert first.criteria[1].history[0].status == "assisted"
        translated = deepcopy(j)
        translated.update(submission="translation", exposure=2)
        assert not evaluate(m, a, helped, translated)[-1].confirmed
        other = observation(m, "homework", "justification")
        combined = evaluate(m, a, helped, translated, other)[-1]
        assert combined.confirmed == (revision == 2)
        if revision == 1:
            assert "в одной работе" in combined.nextStep
        assert evaluate(m, a, j)[-1].confirmed
        a["observed"] = NOW - timedelta(days=90)
        expired = evaluate(m, a, j)[-1]
        assert (
            not expired.confirmed and expired.criteria[0].history[0].status == "expired"
        )


def test_directed_transfer_ks3():
    old = programs()["physics-9"]
    old.update(bindings("science-ks3", curriculum=Ref("eng-science")))
    old["steps"]["diagnostic"]["view"] = "distance-graph"
    target = programs()["physics-9"]
    rows = [observation(old, "diagnostic", c) for c in ("mean-speed", "stop")]
    read, measure, vector, average = evaluate(old, *rows, target=target)
    assert average.confirmed and average.criteria[0].mapping
    assert not any(goal.confirmed for goal in [read, measure, vector])
    assert average.criteria[0].history[0].submissionId == "submission-diagnostic"
    assert not evaluate(
        target, observation(target, "diagnostic", "mean-speed"), target=old
    )[-1].confirmed
    rows[0]["context"]["view"] = "graph"
    assert not evaluate(old, *rows, target=target)[-1].confirmed


@pytest.mark.parametrize(
    "change",
    [
        {"status": "disputed"},
        {"status": "revoked"},
        {"criterion_revision": 2},
        {"mode": "training"},
        {"observed": NOW + timedelta(seconds=1)},
        {"latest": 2},
        {"exposure": 2},
        {"decision": {"level": "partial", "assistance": [], "uncertain": False}},
        {"decision": {"level": "complete", "assistance": [], "uncertain": True}},
    ],
)
def test_insufficient(change):
    m = programs()["physics-intro"]
    row = observation(m, "diagnostic", "distance", **change)
    assert not evaluate(m, row)[1].confirmed


def test_growth_and_self_report():
    m = programs()["physics-intro"]
    assert not any(g.confirmed for g in evaluate(m))
    later = observation(m, "probe", "stop", observed=NOW)
    assert evaluate(m, later)[0].criteria[0].change == "Первое подтверждение"
    first = observation(m, "diagnostic", "stop")
    first["decision"]["level"] = "incorrect"
    assert "После затруднения" in evaluate(m, first, later)[0].criteria[0].change
    training = observation(m, "practice", "distance")
    assert not evaluate(m, training)[1].confirmed
    repeat = observation(m, "probe", "distance", exposure=2)
    assert not evaluate(m, repeat)[1].confirmed


@pytest.mark.skipif(os.getenv("LEARNING_LAB_TEST") != "1", reason="Docker lab")
def test_switch_and_revise():
    from scripts.learning_lab.bootstrap import bootstrap
    from services.courses.http.auth import authorize
    from services.courses.learning import assessment, executor, publication, session
    from services.courses.storage import connect, uid
    from services.courses.tests.test_learning_session import action, answer, start

    env = os.environ.copy()
    try:
        bootstrap("progress-tests")
        port, student, eid = start("physics-intro")
        actors = seed()["actors"]
        answer(student, eid, {"stop": "1–2 с", "distance": "3 м"})
        assert executor.tick(access=port.gateway)
        action(student, eid, "next")
        with connect() as db:
            old, _, attempt, _ = session.context(db, student, eid)
            assert old["stage"] == "observe"
            editor = authorize(db, *student.scope, "author", 1)
            teacher = authorize(db, *student.scope, actors["teacher"]["subject_id"], 1)
            m = programs()["physics-9"]
            m["edition"] = uid()
            ver = db.execute(
                "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                (*student.scope, m["course"]),
            ).fetchone()
            caps = m["requiredCapabilities"]
            plan = publication.prepare(m, port, families=families(), capabilities=caps)
            edition = publication.publish(
                db,
                editor,
                plan,
                expected=ver[0] if ver else 0,
                fingerprint=plan.fingerprint,
            )
            view = progress.Progress.model_validate(progress.report(db, student))
            assert view.independentWorks == 1
            [first] = view.courses
            assert first.completedSteps == 1 and all(g.confirmed for g in first.goals)
            target = next(t for t in first.comparisons if t.editionId == edition)
            assert target.available and target.changed
            assert sum(g.confirmed for g in target.goals) == 1
            skip = list(progress.evidence(db, student, m))
            assert [item.criterion.id for item in skip] == ["distance"]

            def switch(who, version):
                return progress.confirm(
                    db, who, eid, version, edition, teacher.subject, caps
                )

            peer = authorize(db, *student.scope, actors["peer"]["subject_id"], 1)
            assert progress.report(db, peer)["courses"] == []
            with pytest.raises(Failure):
                switch(peer, first.version)
            with pytest.raises(Failure):
                switch(student, first.version - 1)
            new = switch(student, first.version)
            assert session.context(db, student, eid)[2]["id"] == attempt["id"]

            def current():
                v = progress.Progress.model_validate(progress.report(db, student))
                assert v.independentWorks == 1
                return {
                    c.enrollmentId: {g.requirementId: g for g in c.goals}
                    for c in v.courses
                }

            before = current()
            original = before[eid]["motion-path"].criteria[0].history[0]
            assert before[new["id"]]["motion-path"].criteria[0].history == [original]
            assert not before[new["id"]]["motion-graph"].confirmed
            assessment.revise(
                db,
                teacher,
                eid,
                original.submissionId,
                "distance",
                1,
                "Нужна новая проверка",
            )
            after = current()
            assert after[eid]["motion-observation"] == before[eid]["motion-observation"]
            for who in (eid, new["id"]):
                goal = after[who]["motion-path"]
                assert not goal.confirmed
                assert [r.status for r in goal.criteria[0].history] == [
                    "superseded",
                    "revoked",
                ]
            assert list(progress.evidence(db, student, m)) == []
            assert db.execute(
                "SELECT count(*) FROM learning_credits WHERE observation=%s AND stale",
                (original.observationId,),
            ).fetchone() == (2,)
    finally:
        os.environ.clear()
        os.environ.update(env)
