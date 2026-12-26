"""Personal comparisons preserve ownership and explicit transfer consent."""

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import pilot_f9, programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import pilot_access, progress, publication, session
from services.courses.storage import connect, uid
from services.courses.tests.test_learning_session import Port
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_returning_pilot_editions_use_distinct_fresh_families():
    from services.courses.learning.tool_sources import assessment_plan

    class Local:
        review = staticmethod(pilot_f9.supports)

    for family in ("F2", "F4"):
        manifest = pilot_f9.edition(family)
        result = publication.prepare(manifest, Local(), families=pilot_f9.families(),
                                     capabilities=manifest["requiredCapabilities"])
        assert result.ready, result.gaps
        transfer = manifest["steps"]["transfer"]
        assert transfer["variant"]["id"] == family + "-graph"
        assert manifest["placements"]["transfer-prompt"]["resource"] == programs.ref(family + "-graph")
        assert manifest["steps"]["probe"]["variant"]["id"] == "F3-graph"
        assert manifest["entry"] == "diagnostic"
        assert manifest["steps"]["diagnostic"]["criteria"] == ["stop"]
        assert manifest["placements"]["diagnostic-prompt"]["resource"] == programs.ref("F5-graph")
        assert pilot_f9.documents()[0]["objectId"] == "F5-graph"
        placement = manifest["placements"]["transfer-prompt"]
        assert assessment_plan(placement, "average", "mean-speed", "physics.compare@1")
        assert set(transfer["criteria"]) == {
            "stop", "distance", "velocity", "displacement", "justification", "mean-speed"}
        from services.courses.learning.lesson_assessment import review_step

        assert review_step(manifest, "transfer-prompt") == ("transfer", transfer)
        assert transfer["transitions"]["success"] == "@finish"
        assert pilot_f9.families()[transfer["variant"]["id"]] == family
    assert pilot_access.RETURN_COURSES == set(pilot_f9.COURSES.values())


def test_owned_personal_target_requires_explicit_confirm(library_lab):  # noqa: F811
    # The fixture supplies an independent PostgreSQL and Library instance.
    actor_info = lab_actors()
    with connect() as db:
        student = authorize(db, *[actor_info["learner"][k] for k in ("app_id", "tenant_id", "subject_id")], 1)
        peer = authorize(db, *[actor_info["peer"][k] for k in ("app_id", "tenant_id", "subject_id")], 1)
        teacher = actor_info["teacher"]["subject_id"]
        original = programs.mastery_programs()["physics-intro"]
        source = session.enrollment(db, student, library_lab, teacher, original["requiredCapabilities"])
        target = programs.mastery_programs(seen={"F1"})["physics-9"]
        prepared = publication.prepare(target, Port(), families=programs.families(),
                                       capabilities=target["requiredCapabilities"])
        assert prepared.ready, prepared.gaps
        ident = "personal-" + uid()
        db.execute("""INSERT INTO learning_previews
            (id,app_id,tenant_id,subject_id,digest,report,manifest,compiled,request)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (ident, *student.owner, prepared.fingerprint, Jsonb(prepared.report(0)), Jsonb(target),
             Jsonb(prepared.plan), Jsonb({"input": {"origin": {"kind": "template"}}})))
        view = progress.Progress.model_validate(progress.report(db, student))
        old = next(c for c in view.courses if c.enrollmentId == source["id"])
        choice = next(c for c in old.comparisons if c.editionId == ident)
        assert choice.available
        assert ident not in {t["id"] for t in progress._targets(db, peer)}
        with pytest.raises(Failure):
            progress.confirm(db, peer, source["id"], old.version, ident, teacher, target["requiredCapabilities"])
        with pytest.raises(Failure):
            progress.confirm(db, student, source["id"], old.version - 1, ident, teacher, target["requiredCapabilities"])
        new = progress.confirm(db, student, source["id"], old.version, ident, teacher, target["requiredCapabilities"])
        event = db.execute("""SELECT payload FROM learning_events WHERE enrollment=%s
            AND kind='programme-confirmed'""", (new["id"],)).fetchone()[0]
        assert event["previous"] == source["id"] and event["edition"] == library_lab


def test_returning_editions_resolve_real_library_and_diagnostic_choices(library_lab, monkeypatch):  # noqa: F811
    import json
    import os

    from services.courses.learning import lesson_presentations, mastery
    from services.courses.learning.tool_sources import (
        AssessmentSources,
        assessment_reference,
    )

    pilot_f9.install(os.environ)
    editions = {family: pilot_f9.publish(os.environ, family) for family in ("F2", "F4")}
    actors = lab_actors()
    learner = actors["learner"]
    monkeypatch.setenv("COURSES_PILOT_F1_OWNER", json.dumps(
        [learner[k] for k in ("app_id", "tenant_id", "subject_id")]))
    with connect() as db:
        actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
        for family, edition in editions.items():
            manifest = publication.edition(db, actor, edition)["manifest"]
            for pid, criterion in (("diagnostic-prompt", "stop"), ("transfer-prompt", "mean-speed")):
                placement = {**manifest["placements"][pid], "id": pid}
                ref = assessment_reference(placement)
                data = AssessmentSources(actor, placement, criterion, ref, "physics.compare@1")(ref, "teach")
                assert data["kind"] == "motion.linear"
            assert manifest["steps"]["transfer"]["variant"]["id"] == family + "-graph"
            e = session.enrollment(db, actor, edition, actors["teacher"]["subject_id"],
                                   [*manifest["requiredCapabilities"], "mastery.v1"])
            _, binding = mastery.binding(db, actor, e["id"])
            create = mastery.claim(db)
            assert create["binding"] == binding["id"] and create["kind"] == "create"
            db.execute("UPDATE learning_mastery_commands SET status='confirmed' WHERE id=%s", (create["id"],))
            command = uid()
            db.execute("""INSERT INTO learning_mastery_commands(id,binding,kind,payload)
                VALUES(%s,%s,'turn',%s)""", (command, binding["id"], Jsonb({
                    "purpose": "diagnostic", "diagnosticGoals": [{"goalId": "read"}]})))
            job = mastery.claim(db)
            assert job["id"] == command
            binding["_capabilities"] = lesson_presentations.CAPABILITIES
            _, choices = lesson_presentations._choices(db, actor, e, binding, manifest, "read", job["id"])
            assert choices and all(o["source"]["id"] == "learning-demo:F5-graph" for o in choices.values())
            db.execute("UPDATE learning_mastery_commands SET status='confirmed' WHERE id=%s", (job["id"],))
