"""Presentation protocol on disposable Courses PG and real Library."""
# ruff: noqa: F811

import pytest
from psycopg.types.json import Jsonb

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import lesson_presentations as presentations
from services.courses.learning import mastery, mastery_guard, session, work
from services.courses.storage import connect
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def declare(db, command):
    db.execute(
        "UPDATE learning_mastery_commands SET payload=payload || %s WHERE id=%s",
        (Jsonb({"toolCapabilities": sorted(presentations.CAPABILITIES)}), command),
    )


def test_pinned_presentation_delivery_and_continuation(
    library_lab, monkeypatch, tmp_path
):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    names = lab_actors()
    learner, teacher = names["learner"], names["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        e = session.enrollment(
            db,
            actor,
            library_lab,
            teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, b = mastery.binding(db, actor, e["id"])
        job = mastery.claim(db)
        assert job["binding"] == b["id"]
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute(
            """INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
          VALUES(%s,%s,%s,1000,true,true)""",
            (
                b["id"],
                "fixture",
                Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants]),
            ),
        )
        state = {
            "map": [
                {"id": "module" if o["id"] == "observe" else "module-" + o["id"],
                 "client_ref": o["id"], "knowledge_points": [
                     {"id": "point-" + o["id"], "client_ref": o["id"],
                      "prerequisite_ids": ["point-" + k for k in o.get("prerequisite_ids", [])],
                      "source_refs": o.get("source_refs", []),
                      "required_visual_tasks": o.get("required_visual_tasks", [])}]}
                for o in b["topic"]["objectives"]
            ],
            "active_module_id": "module",
        }
        assert mastery.valid_map(b["topic"], state)
        db.execute(
            "UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
            (Jsonb({"state": state}), b["id"]),
        )
        declare(db, job["id"])
    choices = presentations.native(b["id"], job["id"], job["lease"], "options", {})
    option = next(o for o in choices["options"] if o["operation"] == "physics.ruler@1")
    args = {
        "contextVersion": choices["contextVersion"],
        "requestKey": option["requestKey"],
        "optionId": option["id"],
        "operation": option["operation"],
        "address": {"interval": [2, 4]},
        "panels": ["position", "distance"],
    }
    issued = presentations.native(b["id"], job["id"], job["lease"], "present", args)
    observed = presentations.native(
        b["id"], job["id"], job["lease"], "observe", {"presentationId": issued["id"]}
    )
    assert set(observed["control"]) == {
        "revision",
        "open",
        "controller",
        "offerControl",
        "playing",
    }
    assert observed["status"] == "queued"
    with pytest.raises(Failure):
        presentations.native(
            b["id"],
            job["id"],
            job["lease"],
            "control",
            {
                "presentationId": issued["id"],
                "revision": observed["control"]["revision"],
                "requestKey": "wrong",
                "operation": {"type": "close"},
            },
        )
    assert (
        presentations.native(b["id"], job["id"], job["lease"], "present", args)
        == issued
    )
    with pytest.raises(Failure):
        presentations.native(
            b["id"],
            job["id"],
            job["lease"],
            "present",
            {**args, "address": {"time": 3}},
        )
    q = {"question_id": "native-question", "presentation_id": issued["id"]}
    state = {**state, "pending_question": q}
    with connect() as db:
        presentations.bind_question(db, b["id"], job["id"], state, "action", 1)
        db.execute(
            """UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,
            action_version=1,status='waiting_input' WHERE id=%s""",
            (
                Jsonb({"state": state}),
                Jsonb({"actionId": "action", "questionId": "public-question",
                       "prompt": "Время покоя означает горизонтальные участки графика. Назови остановку.",
                       "messages": [{"id": "action", "actionId": "action", "role": "teacher",
                                     "text": "Время покоя означает горизонтальные участки графика. Назови остановку."}]}),
                b["id"],
            ),
        )
        view = presentations.view(db, actor, e["id"])[0]
        assert view["requiredParts"] == ["ruler", "position", "distance"]
        assert any(
            t["tool"] == "plot@1" and t["quantity"] == "distance"
            for t in view["public"]["tools"]
        )
        assert {
            t["quantity"] for t in view["public"]["tools"] if t["tool"] == "plot@1"
        } == {"position", "distance"}
        assert view["status"] == "queued" and not presentations.ready(
            db, actor, e["id"], 1, "action", presentations.CAPABILITIES
        )
        from services.courses.learning import voice_mastery

        public = mastery.public(db, actor, e["id"])
        assert public["questionDeferred"] and not public["prompt"] and not public["messages"]
        assert public["questionId"] is None and not public["parts"]
        assert not voice_mastery.speeches(db, actor, "mastery", e["id"])
    base = {
        "generation": 1,
        "actionId": "action",
        "presentationId": issued["id"],
        "presentationVersion": view["version"],
        "revision": 1,
        "toolCapabilities": sorted(presentations.CAPABILITIES),
    }
    with connect() as db:
        presentations.control(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "control": {
                    "type": "take_control",
                },
            },
            "take",
        )
    with pytest.raises(Failure), connect() as db:
        # A later device declaration cannot add motion to the pinned instance.
        presentations.control(db, actor, e["id"], 1, {
            **base, "revision": 2,
            "toolCapabilities": sorted(presentations.DEVICE_CAPABILITIES),
            "control": {"type": "rate", "rate": 0.5},
        }, "unavailable-motion")
    receipt = {
        "kind": "shown",
        "parts": ["ruler", "position", "distance"],
        "address": {"time": 3},
    }
    with pytest.raises(Failure), connect() as db:
        presentations.observe(
            db, actor, e["id"], 1, {**base, "sequence": 0, "receipt": receipt}
        )
    with connect() as db:
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "revision": 2,
                "sequence": 0,
                "receipt": {
                    **receipt,
                    "kind": "interrupted",
                    "address": {"interval": [2, 4]},
                },
            },
        )
        assert not presentations.ready(
            db, actor, e["id"], 1, "action", presentations.CAPABILITIES
        )
    with connect() as db:
        correct = {**receipt, "address": {"interval": [2, 4]}}
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {**base, "revision": 2, "sequence": 1, "receipt": correct},
        )
        assert presentations.ready(
            db, actor, e["id"], 1, "action", presentations.CAPABILITIES
        )
        public = mastery.public(db, actor, e["id"])
        assert not public["questionDeferred"] and public["questionId"] == "public-question"
        assert voice_mastery.speeches(db, actor, "mastery", e["id"])
        assert not presentations.ready(
            db,
            actor,
            e["id"],
            1,
            "action",
            presentations.CAPABILITIES - {"static-plot"},
        )
        assert not presentations.ready(db, actor, e["id"], 1, "action", [])
        assert (
            mastery._lesson_candidates(
                db, actor, e["id"], mastery.binding(db, actor, e["id"])[1], {}
            )
            == {}
        )
        with pytest.raises(Failure):
            presentations.shared_context(db, actor, e["id"], issued["id"], 2)
        presentations.control(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "revision": 2,
                "control": {"type": "select", "address": {"interval": [2, 4]}},
            },
            "select-for-help",
        )
        # The original display receipt does not prove the new selection was shown.
        with pytest.raises(Failure):
            presentations.shared_context(db, actor, e["id"], issued["id"], 3)
        selection_receipt = {"kind": "shown", "parts": ["ruler"],
                             "address": {"interval": [2, 4]}, "selection": {"interval": [2, 4]}}
        with pytest.raises(Failure):
            presentations.observe(db, actor, e["id"], 1, {**base, "revision": 3, "sequence": 2,
                "receipt": {**selection_receipt, "selection": {"interval": [1, 4]}}})
        presentations.observe(db, actor, e["id"], 1, {**base, "revision": 3, "sequence": 2,
            "receipt": selection_receipt})
        shared, grant = presentations.shared_context(
            db, actor, e["id"], issued["id"], 3
        )
        assert shared["selection"] == {"interval": [2, 4]}
        assert shared["points"][0]["time"] == 2 and shared["points"][-1]["time"] == 4
        assert presentations.check_shared_context(db, actor, e["id"], grant) == shared
        # Another panel's receipt does not erase the selection receipt.
        presentations.observe(db, actor, e["id"], 1, {
            **base, "revision": 3, "sequence": 3,
            "receipt": {"kind": "shown", "parts": ["position"], "address": {"interval": [2, 4]}},
        })
        assert presentations.check_shared_context(db, actor, e["id"], grant) == shared
        presentations.observe(db, actor, e["id"], 1, {
            **base, "revision": 3, "sequence": 4,
            "receipt": {"kind": "interrupted", "parts": ["ruler"], "address": {"interval": [2, 4]}},
        })
        with pytest.raises(Failure):
            presentations.shared_context(db, actor, e["id"], issued["id"], 3)
        presentations.observe(db, actor, e["id"], 1, {
            **base, "revision": 3, "sequence": 5, "receipt": selection_receipt,
        })
        assert presentations.check_shared_context(db, actor, e["id"], grant) == shared
        from services.courses.learning import lesson_controls

        presentations.control(
            db,
            actor,
            e["id"],
            1,
            {**base, "revision": 3, "control": {"type": "return_control"}},
            "return-for-focus",
        )
        row, instance = presentations._current(db, actor, e["id"], issued["id"], 1)
        lesson_controls.apply(
            db,
            row,
            instance,
            4,
            "focus-time",
            {"type": "focus", "address": {"time": 3}},
        )
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "revision": 5,
                "sequence": 6,
                "receipt": {
                    "kind": "interrupted",
                    "parts": ["ruler"],
                    "address": {"time": 3},
                },
            },
        )
        row, instance = presentations._current(db, actor, e["id"], issued["id"], 1)
        observed = presentations._model_control(db, row, instance)
        assert observed["shownAddress"] == {"interval": [2, 4]}
        assert observed["lastObservation"] == {
            "kind": "interrupted",
            "parts": ["ruler"],
            "address": {"time": 3},
        }
        assert presentations._observation(db, row)["status"] == "interrupted"
        assert not presentations.ready(
            db, actor, e["id"], 1, "action", presentations.CAPABILITIES
        )
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "revision": 5,
                "sequence": 7,
                "receipt": {
                    "kind": "shown",
                    "parts": ["ruler"],
                    "address": {"time": 3},
                },
            },
        )
        assert presentations._model_control(db, row, instance)["lastObservation"][
            "address"
        ] == {"time": 3}
        data, address, latest = presentations._observed_example(
            db, row, instance["public"]["data"]
        )
        assert address == {"interval": [2, 4]}
        assert latest == {"kind": "shown", "address": {"time": 3}, "parts": ["ruler"]}
        assert data["t"][0] == 2 and data["t"][-1] == 4
        # A follow-up preserving the native question keeps the original presentation.
        presentations.bind_question(db, b["id"], "other-command", state, "action", 2)
        db.execute(
            "UPDATE learning_mastery_bindings SET action_version=2 WHERE id=%s",
            (b["id"],),
        )
        assert presentations.ready(
            db, actor, e["id"], 2, "action", presentations.CAPABILITIES
        )
        presentations.meeting_boundary(db, b["id"], 2)
        db.execute(
            "UPDATE learning_mastery_bindings SET action_version=3 WHERE id=%s",
            (b["id"],),
        )
        assert presentations.ready(
            db, actor, e["id"], 3, "action", presentations.CAPABILITIES
        )
        with pytest.raises(Failure):
            presentations.check_shared_context(db, actor, e["id"], grant)
        public_question = mastery._public_id(b["id"], "question", "native-question")
        attempt = work.begin(
            db,
            e,
            step="mastery",
            variant="mastery",
            revision=1,
            family=b["id"],
            mode="training",
            subject="motion.v1",
            evaluation_ref=public_question,
            criteria={"stop": 1},
            context={
                "binding": b["id"],
                "goal": "observe",
                "question": public_question,
            },
        )
        e["state"]["attempt"] = attempt
        db.execute(
            "UPDATE learning_enrollments SET state=%s WHERE id=%s",
            (Jsonb(e["state"]), e["id"]),
        )
        presentations.attach_training_attempt(db, b["id"], "native-question", attempt)
        assert (
            presentations.transition_for_question(db, b["id"], "follow-up", state)
            is None
        )
    with pytest.raises(Failure), connect() as db:
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {**base, "revision": 3, "sequence": 2, "receipt": correct},
        )


def test_approved_assessment_is_fresh_and_never_inferred_from_text(
    library_lab, monkeypatch, tmp_path
):
    from services.courses.learning import work

    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    names = lab_actors()
    learner, teacher = names["learner"], names["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        e = session.enrollment(
            db,
            actor,
            library_lab,
            teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, b = mastery.binding(db, actor, e["id"])
        job = mastery.claim(db)
        state = {
            "map": [{"id": "module", "client_ref": "journey"}],
            "active_module_id": "module",
        }
        db.execute(
            """UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,action_version=1
                      WHERE id=%s""",
            (Jsonb({"state": state}), Jsonb({"actionId": "action"}), b["id"]),
        )
        declare(db, job["id"])
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute(
            """INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
          VALUES(%s,%s,%s,1000,false,true)""",
            (
                b["id"],
                "fixture",
                Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants]),
            ),
        )
    options = presentations.native(
        b["id"], job["id"], job["lease"], "options", {"goal": "Проверить понимание"}
    )
    assert all("evaluationRef" not in o for o in options["options"])
    with connect() as db:
        attempt = work.begin(
            db,
            e,
            step="mastery",
            variant="mastery",
            revision=1,
            family=b["id"],
            mode="assessment",
            subject="motion.v1",
            evaluation_ref="probe-prompt",
            criteria={"stop": 1, "distance": 1},
            context={"binding": b["id"], "goal": "journey", "question": "held"},
        )
        e["state"]["attempt"] = attempt
        db.execute(
            "UPDATE learning_enrollments SET state=%s WHERE id=%s",
            (Jsonb(e["state"]), e["id"]),
        )
    options = presentations.native(
        b["id"], job["id"], job["lease"], "options", {"goal": "Прочитать график"}
    )
    option = next(o for o in options["options"] if o["operation"] == "physics.ruler@1")
    args = {
        "contextVersion": options["contextVersion"],
        "requestKey": option["requestKey"],
        "optionId": option["id"],
        "operation": option["operation"],
    }
    with pytest.raises(Failure):
        presentations.native(
            b["id"],
            job["id"],
            job["lease"],
            "present",
            {**args, "address": {"time": 2}},
        )
    issued = presentations.native(b["id"], job["id"], job["lease"], "present", args)
    authorization = presentations.native(
        b["id"], job["id"], job["lease"], "assessment_question", {"goal": "journey"}
    )
    assert authorization == {"status": "authorized", "id": issued["id"], "revision": 1}
    for invalid in (
        {"presentationId": issued["id"], "goal": "journey"},
        {"presentationId": issued["id"], "goal": "journey", "revision": 2},
        {"presentationId": issued["id"], "goal": "other", "revision": 1},
    ):
        with pytest.raises(Failure):
            presentations.native(b["id"], job["id"], job["lease"], "question", invalid)
    assert presentations.native(b["id"], job["id"], job["lease"], "question", {
        "presentationId": issued["id"], "goal": "journey", "revision": 1,
    }) == {"id": issued["id"], "status": "queued"}
    q = {"question_id": "assessment-q", "presentation_id": issued["id"]}
    state = {**state, "pending_question": q}
    with connect() as db:
        presentations.bind_question(db, b["id"], job["id"], state, "action", 1)
        db.execute(
            "UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
            (Jsonb({"state": state}), b["id"]),
        )
        assert not presentations.ready(
            db, actor, e["id"], 1, "action", presentations.CAPABILITIES
        )
        _, public = presentations._current(db, actor, e["id"], issued["id"], 1)
        assert (
            public["public"]["mode"] == "assessment"
            and "values" not in public["public"]
        )
        assert "evaluationRef" not in public["public"]
        db.execute(
            "UPDATE learning_attempts SET assistance=%s WHERE id=%s",
            (Jsonb({"stop": ["help"]}), attempt),
        )
    with connect() as db:
        row, _ = presentations._current(db, actor, e["id"], issued["id"], 1)
        assert row["question_id"] == "assessment-q"
        active = work.active(db, e, attempt)
        assert active["mode"] == "assessment"
        assert active["assistance"] == {"stop": ["help"]}
        assert "distance" not in active["assistance"]
        assert presentations.view(db, actor, e["id"])
        assert not presentations.ready(db, actor, e["id"], 1, "action", presentations.CAPABILITIES)
        presentations.observe(db, actor, e["id"], 1, {
            "generation": 1, "actionId": "action", "presentationId": issued["id"],
            "presentationVersion": public["version"], "revision": row["revision"],
            "sequence": 0, "toolCapabilities": sorted(presentations.CAPABILITIES),
            "receipt": {"kind": "shown", "parts": ["ruler"], "address": row["address"]},
        })
        assert presentations.ready(db, actor, e["id"], 1, "action", presentations.CAPABILITIES)


def test_aliases_share_freshness_identity():
    from services.courses.learning import tool_catalog, tool_sources
    from services.courses.storage import digest

    refs = []
    for name in ("F2-ruler", "F2-graph"):
        _checksum, source = tool_sources.ASSESSMENT_REVIEWED[name]
        ref = {"id": "learning-demo:" + name, "revision": 1, "digest": digest(source)}
        refs.append(tool_catalog.validate_source(ref, source)[1])
    assert refs[0] == refs[1]


def test_diagnostic_orphan_is_private_and_can_be_requested_again(
    library_lab, monkeypatch, tmp_path
):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    learner, teacher = (lab_actors()[k] for k in ("learner", "teacher"))
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        e = session.enrollment(
            db,
            actor,
            library_lab,
            teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, b = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)
        db.execute(
            "UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,expires=NULL WHERE id=%s",
            (create["id"],),
        )
        state = {
            "map": [{"id": "module", "client_ref": "observe"}],
            "active_module_id": "module",
        }
        db.execute(
            """UPDATE learning_mastery_bindings SET snapshot=%s,public_state=%s,
            status='ready',action_version=1 WHERE id=%s""",
            (Jsonb({"state": state}), Jsonb({"actionId": "action"}), b["id"]),
        )
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute(
            """INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
            VALUES(%s,%s,%s,1000,false,true)""",
            (
                b["id"],
                "fixture",
                Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants]),
            ),
        )
        request = {
            "generation": b["generation"],
            "purpose": "diagnostic",
            "actionId": "action",
            "questionId": None,
            "text": "",
            "toolCapabilities": sorted(presentations.CAPABILITIES),
        }
        # An unavailable fresh task is reported without consuming a model turn.
        from services.courses.learning import lesson_assessment

        with monkeypatch.context() as patch:
            patch.setattr(lesson_assessment, "fresh_candidate", lambda *_a, **_kw: False)
            for key in ("unavailable-one", "unavailable-two"):
                mastery.turn(db, actor, e["id"], 1, key, request)
            assert mastery.public(db, actor, e["id"])["diagnosticNotice"]
            assert not db.execute(
                "SELECT 1 FROM learning_mastery_commands WHERE binding=%s AND status='queued'",
                (b["id"],),
            ).fetchone()
        mastery.turn(db, actor, e["id"], 1, "diagnostic-one", request)
        job = mastery.claim(db)
        assert job["binding"] == b["id"]
        declare(db, job["id"])
    options = presentations.native(b["id"], job["id"], job["lease"], "options", {})
    option = next(o for o in options["options"] if o["mode"] == "assessment")
    args = {
        "contextVersion": options["contextVersion"],
        "requestKey": option["requestKey"],
        "optionId": option["id"],
        "operation": option["operation"],
    }
    issued = presentations.native(b["id"], job["id"], job["lease"], "present", args)
    with connect() as db:
        # An ordinary text reply cannot bind an assessment without a native question.
        presentations.bind_question(db, b["id"], job["id"], state, "action", 1)
        assert (
            db.execute(
                "SELECT action_id FROM learning_lesson_presentations WHERE id=%s",
                (issued["id"],),
            ).fetchone()[0]
            is None
        )
        # Simulate the previously persisted orphan without modifying a live database.
        db.execute(
            """UPDATE learning_lesson_presentations SET action_id='action',action_version=1
            WHERE id=%s""",
            (issued["id"],),
        )
        db.execute(
            "UPDATE learning_mastery_commands SET status='confirmed' WHERE id=%s",
            (job["id"],),
        )
        db.execute(
            "UPDATE learning_mastery_bindings SET status='ready' WHERE id=%s",
            (b["id"],),
        )
        assert presentations.view(db, actor, e["id"]) == []
        mastery.turn(db, actor, e["id"], 1, "diagnostic-two", request)
        second = mastery.claim(db)
        declare(db, second["id"])
    options = presentations.native(
        b["id"], second["id"], second["lease"], "options", {}
    )
    assert any(o["mode"] == "assessment" for o in options["options"])


def test_example_task_requires_current_shown_training(
    library_lab, monkeypatch, tmp_path
):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    actors = lab_actors()
    learner, teacher = actors["learner"], actors["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        e = session.enrollment(
            db,
            actor,
            library_lab,
            teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, b = mastery.binding(db, actor, e["id"])
        job = mastery.claim(db)
        state = {
            "map": [{"id": "module", "client_ref": "observe"}],
            "active_module_id": "module",
        }
        db.execute(
            "UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
            (Jsonb({"state": state}), b["id"]),
        )
        declare(db, job["id"])
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute(
            """INSERT INTO learning_mastery_guards
        (binding,identity,grants,token_limit,scoped,lesson_tools)
        VALUES(%s,%s,%s,1000,true,true)""",
            (
                b["id"],
                "fixture",
                Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants]),
            ),
        )
    choices = presentations.native(b["id"], job["id"], job["lease"], "options", {})
    option = next(o for o in choices["options"] if o["operation"] == "physics.ruler@1")
    issued = presentations.native(
        b["id"],
        job["id"],
        job["lease"],
        "present",
        {
            "contextVersion": choices["contextVersion"],
            "requestKey": option["requestKey"],
            "optionId": option["id"],
            "operation": option["operation"],
        },
    )
    with connect() as db:
        presentations.bind_question(db, b["id"], job["id"], state, "action", 1)
        db.execute(
            """UPDATE learning_mastery_bindings SET public_state=%s,action_version=1,
                   status='ready' WHERE id=%s""",
            (Jsonb({"actionId": "action"}), b["id"]),
        )
        db.execute(
            """UPDATE learning_mastery_commands SET status='confirmed',lease=NULL,
                   expires=NULL WHERE id=%s""",
            (job["id"],),
        )
        view = presentations.view(db, actor, e["id"])[0]
        assert not view["canRequestExampleTask"]
        base = {
            "generation": b["generation"],
            "actionId": "action",
            "presentationId": issued["id"],
            "presentationVersion": view["version"],
            "toolCapabilities": sorted(presentations.CAPABILITIES),
        }
        presentations.control(
            db,
            actor,
            e["id"],
            1,
            {**base, "revision": 1, "control": {"type": "take_control"}},
            "take",
        )
        presentations.observe(
            db,
            actor,
            e["id"],
            1,
            {
                **base,
                "revision": 2,
                "sequence": 0,
                "receipt": {
                    "kind": "shown",
                    "parts": view["requiredParts"],
                    "address": view["address"],
                },
            },
        )
        view = presentations.view(db, actor, e["id"])[0]
        assert view["canRequestExampleTask"]
        request = {
            "generation": b["generation"],
            "actionId": "action",
            "questionId": None,
            "purpose": "example_task",
            "text": "",
            "toolCapabilities": sorted(presentations.CAPABILITIES),
            "lessonSpace": {"id": issued["id"], "revision": view["revision"]},
        }
        with pytest.raises(Failure):
            mastery.turn(
                db, actor, e["id"], 1, "no-device", {**request, "toolCapabilities": []}
            )
        with pytest.raises(Failure):
            mastery.turn(
                db,
                actor,
                e["id"],
                1,
                "stale",
                {**request, "lessonSpace": {"id": issued["id"], "revision": 1}},
            )
        receipt = mastery.turn(db, actor, e["id"], 1, "example", request)
        assert mastery.turn(db, actor, e["id"], 1, "example", request) == receipt
        queued = mastery.claim(db)
        assert queued["payload"]["purpose"] == "example_task"
        assert queued["payload"]["lesson_context"]["presentationId"] == issued["id"]
        grant = queued["payload"]["lesson_grant"]["example"]
        assert (
            presentations.check_example_context(
                db, actor, e["id"], grant, presentations.CAPABILITIES
            )["presentationId"]
            == issued["id"]
        )

    # Teaching permission alone does not authorize sending this example to a model.
    import os

    from scripts.learning_lab import library
    from services.courses.storage import uid

    access = {
        "collectionId": programs.COLLECTION,
        "ref": programs.ref("F1-ruler"),
        "recipient": {"application": learner["app_id"], "tenant": learner["tenant_id"]},
        "expectedPolicyRevision": 2,
        "rights": [right for right in programs.RIGHTS if right != "model"],
    }

    class NeverCalled:
        def turn(self, *_args, **_kwargs):
            pytest.fail("A revoked model grant reached the provider")

    with library.client(os.environ, "editor") as editor:
        editor.call("setGrant", access, key=uid())
        try:
            assert mastery.run(queued, provider=NeverCalled())
            with connect() as db:
                assert (
                    db.execute(
                        "SELECT status FROM learning_mastery_commands WHERE id=%s",
                        (queued["id"],),
                    ).fetchone()[0]
                    == "rejected"
                )
                assert mastery.public(db, actor, e["id"])["lastAction"] == {
                    "kind": "turn",
                    "purpose": "example_task",
                    "status": "rejected",
                    "reason": "not_started",
                }
        finally:
            editor.call(
                "setGrant",
                {
                    **access,
                    "expectedPolicyRevision": 3,
                    "rights": list(programs.RIGHTS),
                },
                key=uid(),
            )

    # A historical version lost the presentation on the following example turn.
    # Seed that old representation only in this isolated test database.
    with connect() as db:
        native_action = "native-text-action"
        old_action = mastery._public_id(b["id"], "action", native_action)
        db.execute(
            "UPDATE learning_lesson_presentations SET action_id=%s WHERE id=%s",
            (old_action, issued["id"]),
        )
        db.execute(
            """UPDATE learning_mastery_commands SET status='confirmed',
            payload=jsonb_set(payload,'{action_id}',%s) WHERE id=%s""",
            (Jsonb(native_action), queued["id"]),
        )
        db.execute(
            """UPDATE learning_mastery_bindings SET status='ready',action_version=2,
            public_state=%s WHERE id=%s""",
            (Jsonb({"actionId": "next-action"}), b["id"]),
        )
        assert mastery.public(db, actor, e["id"])["canReconcilePresentation"]
        with db.transaction(force_rollback=True):
            db.execute(
                """UPDATE learning_mastery_commands SET payload=jsonb_set(payload,
                '{lesson_grant,example,version}','\"wrong\"') WHERE id=%s""",
                (queued["id"],),
            )
            with pytest.raises(Failure):
                mastery.recover(
                    db,
                    actor,
                    e["id"],
                    2,
                    "wrong-version",
                    {"generation": b["generation"]},
                )
        with db.transaction(force_rollback=True):
            db.execute(
                """UPDATE learning_lesson_presentations SET control=jsonb_set(control,'{open}','false')
                WHERE id=%s""",
                (issued["id"],),
            )
            assert not mastery.public(db, actor, e["id"])["canReconcilePresentation"]
        with db.transaction(force_rollback=True):
            db.execute(
                """INSERT INTO learning_lesson_presentations
                (id,binding,command,request_key,fingerprint,context_version,goal,criterion,instance,
                 context,address,parts,revision,control,action_id,action_version)
                SELECT %s,binding,command,%s,fingerprint,context_version,goal,criterion,instance,
                 context,address,parts,revision,control,'next-action',2
                FROM learning_lesson_presentations WHERE id=%s""",
                (uid(), uid(), issued["id"]),
            )
            assert not mastery.public(db, actor, e["id"])["canReconcilePresentation"]
        result = mastery.recover(
            db, actor, e["id"], 2, "restore-example", {"generation": b["generation"]}
        )
        assert result["state"] == "confirmed"
        assert presentations.view(db, actor, e["id"])[0]["id"] == issued["id"]
        assert not mastery.public(db, actor, e["id"])["canReconcilePresentation"]
        presentations.bind_question(
            db, b["id"], "dialogue", state, "following-action", 3
        )
        db.execute(
            """UPDATE learning_mastery_bindings SET action_version=3,public_state=%s
            WHERE id=%s""",
            (Jsonb({"actionId": "following-action"}), b["id"]),
        )
        assert presentations.view(db, actor, e["id"])[0]["id"] == issued["id"]


def test_reviewed_assessment_plans_match_published_tasks():
    import hashlib

    from scripts.learning_lab import dt4_programs, g9_review, pilot_f1, pilot_f9
    from services.courses.learning import tool_catalog, tool_sources

    variants = programs.variants()
    published_documents = {
        doc["objectId"]: doc
        for doc in [*pilot_f9.documents(), g9_review.document()]
    }
    found = set()
    for manifest in [*dt4_programs.editions(), pilot_f1.edition(),
                     pilot_f9.edition("F2"), pilot_f9.edition("F4"), g9_review.edition()]:
        for placement in manifest["placements"].values():
            name = placement["resource"]["objectId"]
            if name not in tool_sources.ASSESSMENT_PLANS:
                continue
            goal, template, criteria = tool_sources.ASSESSMENT_PLANS[name]
            if placement["purpose"] != "assess":
                continue
            checksum, source = tool_sources.ASSESSMENT_REVIEWED[name]
            source_name = "F1-ruler" if name == pilot_f1.ASSESS else name
            text = (published_documents[name]["asset"]["text"] if name in published_documents
                    else variants[source_name]["text"])
            assert (
                hashlib.sha256(text.encode()).hexdigest() == checksum
            )
            ref = tool_sources.assessment_reference(placement)
            tool_catalog.validate_source(ref, source)
            assert placement["goal"] == goal
            for criterion in criteria:
                assert criterion in manifest["goals"][goal]["criteria"]
                assert tool_sources.assessment_plan(
                    placement, goal, criterion, template
                )
                assert not tool_sources.assessment_plan(
                    placement, goal, criterion, "wrong@1"
                )
            found.add(name)
    assert found == set(tool_sources.ASSESSMENT_PLANS)


def test_device_capabilities_limit_the_available_composition():
    from services.courses.learning import tool_catalog as catalog

    manual = {"manual-frames", "numeric-position", "input.interval", "input.text"}
    assert catalog.supports("physics.ruler@1", manual)
    assert not catalog.supports("physics.compare@1", manual)
    assert not catalog.supports("physics.ruler@1", set())
    assert (
        "play"
        not in catalog.project_capabilities(
            {"tools": [{"id": "clock", "tool": "time-control@1"}]}, manual
        )["capabilities"]["clock"]
    )


def test_engine_selects_fresh_assessment_after_confirmed_training(
    library_lab, monkeypatch, tmp_path
):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    monkeypatch.setenv("COURSES_MASTERY_HOME", str(tmp_path))
    names = lab_actors()
    learner, teacher = names["learner"], names["teacher"]
    manifest = programs.mastery_programs()["physics-intro"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        e = session.enrollment(
            db,
            actor,
            library_lab,
            teacher["subject_id"],
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
        _, b = mastery.binding(db, actor, e["id"])
        create = mastery.claim(db)

    class Native:
        job = None
        state = None

        def create(self, binding, topic):
            points = {o["id"]: o["id"] + "-point" for o in topic["objectives"]}
            self.state = {
                "path_revision": 1,
                "map": [
                    {
                        "id": o["id"] + "-module",
                        "client_ref": o["id"],
                        "knowledge_points": [
                            {
                                "id": points[o["id"]],
                                "client_ref": o["id"],
                                "prerequisite_ids": [
                                    points[k] for k in o.get("prerequisite_ids", [])
                                ],
                                "source_refs": o.get("source_refs", []),
                                "required_visual_tasks": o.get(
                                    "required_visual_tasks", []
                                ),
                            }
                        ],
                    }
                    for o in topic["objectives"]
                ],
                "active_module_id": "journey-module",
                "attempts": [],
            }
            return {"status": "ready", "state": self.state, "events": []}

        def turn(self, binding, **kwargs):
            if kwargs.get("mastery_answer"):
                choices = presentations.native(
                    binding,
                    self.job["id"],
                    self.job["lease"],
                    "options",
                    {"goal": "Проверить покой и путь"},
                )
                option = next(
                    o for o in choices["options"] if o["mode"] == "assessment"
                )
                assert (
                    option["operation"] == "physics.ruler@1"
                    and not option["helpAllowed"]
                )
                args = {
                    "contextVersion": choices["contextVersion"],
                    "requestKey": option["requestKey"],
                    "optionId": option["id"],
                    "operation": option["operation"],
                }
                issued = presentations.native(
                    binding,
                    self.job["id"],
                    self.job["lease"],
                    "present",
                    args,
                )
                assert (
                    presentations.native(
                        binding, self.job["id"], self.job["lease"], "present", args
                    )
                    == issued
                )
                with pytest.raises(Failure):
                    presentations.native(
                        binding,
                        self.job["id"],
                        self.job["lease"],
                        "present",
                        {**args, "address": {"time": 1}},
                    )
                self.state["attempts"] = [{"question_id": "training-question",
                    "knowledge_point_id": "observe-point", "voided": False, "correct": True}]
                self.state["pending_question"] = {
                    "question_id": "fresh-question",
                    "knowledge_point_id": "observe-point",
                    "presentation_id": issued["id"],
                    "prompt": "Покажи остановку и путь.",
                }
            else:
                unavailable = presentations.native(
                    binding,
                    self.job["id"],
                    self.job["lease"],
                    "options",
                    {"goal": "Проверить"},
                )
                assert unavailable["options"] == []
                self.state["pending_question"] = {
                    "question_id": "training-question",
                    "prompt": "Что означает остановка?",
                }
            return {"status": "waiting_input", "state": self.state, "events": []}

    native = Native()
    assert mastery.run(create, provider=native)
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute(
            """INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
          VALUES(%s,%s,%s,1000,false,true)""",
            (
                b["id"],
                "fixture",
                Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants]),
            ),
        )
        start = mastery.claim(db)
    native.job = start
    assert mastery.run(start, provider=native)
    with connect() as db:
        _, current = mastery.binding(db, actor, e["id"])
        public = current["public_state"]
        mastery.turn(
            db,
            actor,
            e["id"],
            current["action_version"],
            "answer-training",
            {
                "generation": current["generation"],
                "purpose": "answer",
                "text": "Координата постоянна",
                "answers": {},
                "actionId": public["actionId"],
                "questionId": public["questionId"],
                "baseRevision": 0,
                "toolCapabilities": [
                    "manual-frames",
                    "numeric-position",
                    "input.interval",
                    "input.text",
                ],
            },
        )
        next_job = mastery.claim(db)
    native.job = next_job
    assert mastery.run(next_job, provider=native)
    with connect() as db:
        _, current = mastery.binding(db, actor, e["id"])
        attempt = work.active(
            db,
            e,
            work.one(
                db, "SELECT state FROM learning_enrollments WHERE id=%s", (e["id"],)
            )["state"]["attempt"],
        )
        assert (
            attempt["mode"] == "assessment"
            and attempt["evaluation_ref"] == "probe-prompt"
        )
        assert attempt["criteria"] and not attempt["assistance"]
        shown = presentations.view(db, actor, e["id"])
        assert len(shown) == 1 and not presentations.ready(
            db,
            actor,
            e["id"],
            current["action_version"],
            current["public_state"]["actionId"],
            presentations.CAPABILITIES,
        )
        assert (
            presentations.transition_for_question(
                db, b["id"], "later-command", native.state
            )
            is None
        )
        view = shown[0]
        base = {
            "generation": current["generation"],
            "actionId": current["public_state"]["actionId"],
            "presentationId": view["id"],
            "presentationVersion": view["version"],
            "toolCapabilities": sorted(presentations.CAPABILITIES),
        }
        presentations.control(
            db,
            actor,
            e["id"],
            current["action_version"],
            {**base, "revision": 1, "control": {"type": "take_control"}},
            "take-assessment",
        )
        presentations.control(
            db,
            actor,
            e["id"],
            current["action_version"],
            {
                **base,
                "revision": 2,
                "control": {"type": "select", "address": {"interval": [1, 2]}},
            },
            "select-assessment",
        )
        presentations.observe(
            db,
            actor,
            e["id"],
            current["action_version"],
            {
                **base,
                "revision": 3,
                "sequence": 0,
                "receipt": {
                    "kind": "shown",
                    "parts": view["requiredParts"],
                    "address": view["address"],
                    "selection": {"interval": [1, 2]},
                },
            },
        )
        draft = {
            "generation": current["generation"],
            "actionId": base["actionId"],
            "questionId": current["public_state"]["questionId"],
            "baseRevision": 0,
            "text": "Мой расчёт",
            "answers": {},
        }
        mastery.draft(
            db, actor, e["id"], current["action_version"], "typed-draft", draft
        )
        transfer = {
            **draft,
            "baseRevision": 1,
            "text": "",
            "transfer": {
                "presentationId": view["id"],
                "presentationVersion": view["version"],
                "revision": 3,
                "partId": "answer",
            },
        }
        receipt = mastery.draft(
            db, actor, e["id"], current["action_version"], "transfer", transfer
        )
        assert (
            mastery.draft(
                db, actor, e["id"], current["action_version"], "transfer", transfer
            )
            == receipt
        )
        saved = mastery.public(db, actor, e["id"])["draft"]
        assert (
            saved["text"] == "Мой расчёт"
            and saved["transfers"][0]["label"] == "Интервал 1–2 с"
        )
        with pytest.raises(Failure):
            mastery.draft(
                db, actor, e["id"], current["action_version"], "late-transfer", transfer
            )
        mastery.turn(
            db,
            actor,
            e["id"],
            current["action_version"],
            "submit-transferred",
            {
                **draft,
                "baseRevision": 2,
                "text": "",
                "purpose": "answer",
                "useDraft": True,
                "toolCapabilities": sorted(presentations.CAPABILITIES),
            },
        )
        payload = db.execute(
            "SELECT payload FROM learning_mastery_commands WHERE binding=%s AND kind='turn' ORDER BY created DESC LIMIT 1",
            (b["id"],),
        ).fetchone()[0]
        assert "Мой расчёт" in payload["text"] and "Интервал 1–2 с" in payload["text"]
        assert "{" not in payload["text"] and view["id"] not in payload["text"]
