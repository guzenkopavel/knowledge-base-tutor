"""Control receipts and ownership on a disposable Courses database."""
# ruff: noqa: F811
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from scripts.learning_lab import programs
from scripts.learning_lab.fixtures import lab_actors
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import lesson_controls as controls
from services.courses.learning import lesson_presentations as presentations
from services.courses.learning import mastery, mastery_guard, session
from services.courses.storage import connect, digest
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401


def test_pause_time_is_fenced_to_playing_learner_and_shown_interval():
    data = {"kind": "motion.linear", "t": [0, 2, 4, 6]}
    address = {"interval": [2, 4]}
    assert controls._pause_time(3, address, data, playing=True, controller="learner") == 3
    for time, playing, controller in [(1, True, "learner"), (5, True, "learner"),
                                       (3, False, "learner"), (3, True, "teacher"),
                                       (float("nan"), True, "learner"), (True, True, "learner")]:
        with pytest.raises(Failure):
            controls._pause_time(time, address, data, playing=playing, controller=controller)
    assert controls._pause_time(3, {"time": 3}, data, playing=True, controller="learner") == 3
    assert controls._pause_time(4, {"time": 0}, data, playing=True, controller="learner") == 4
    with pytest.raises(Failure):
        controls._pause_time(4, {"interval": [0, 3]}, data, playing=True, controller="learner")


def test_teacher_learner_control_and_device_fences(library_lab, monkeypatch):
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    manifest = programs.mastery_programs()["physics-intro"]
    names = lab_actors()
    with connect() as db:
        learner = names["learner"]
        actor = authorize(db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1)
        e = session.enrollment(db, actor, library_lab, names["teacher"]["subject_id"],
                               [*manifest["requiredCapabilities"], "mastery.v1"])
        _, binding = mastery.binding(db, actor, e["id"])
        job = mastery.claim(db)
    grants = mastery_guard._collect(actor, manifest)
    with connect() as db:
        db.execute("""UPDATE learning_mastery_commands SET payload=payload || %s WHERE id=%s""",
                   (Jsonb({"toolCapabilities": sorted(presentations.CAPABILITIES)}), job["id"]))
        db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
          VALUES(%s,%s,%s,1000,false,true)""",
          (binding["id"], "fixture", Jsonb([{k: v for k, v in g.items() if k != "text"} for g in grants])))
        state = {"map": [{"id": "module", "client_ref": "observe"}], "active_module_id": "module"}
        db.execute("UPDATE learning_mastery_bindings SET snapshot=%s WHERE id=%s",
                   (Jsonb({"state": state}), binding["id"]))
    options = presentations.native(binding["id"], job["id"], job["lease"], "options", {})
    option = next(o for o in options["options"] if o["operation"] == "physics.ruler@1")
    issued = presentations.native(binding["id"], job["id"], job["lease"], "present", {
        "contextVersion": options["contextVersion"], "requestKey": option["requestKey"],
        "optionId": option["id"], "operation": option["operation"]})
    with connect() as db:
        with db.cursor(row_factory=dict_row) as cur:
            row = cur.execute("SELECT * FROM learning_lesson_presentations WHERE id=%s",
                              (issued["id"],)).fetchone()
            public = cur.execute("SELECT public_data FROM learning_tool_instances WHERE id=%s",
                                 (row["instance"],)).fetchone()["public_data"]
        instance = {"public": public}
        with pytest.raises(Failure):
            controls.apply(db, row, instance, 1, "early", {"type": "focus", "address": {"time": 2}})
        receipt = {"kind": "shown", "parts": row["parts"], "address": row["address"]}
        db.execute("INSERT INTO learning_lesson_presentation_observations VALUES(%s,0,%s,%s,now())",
                   (row["id"], digest(receipt), Jsonb(receipt)))

        def teacher(rev, key, op):
            return controls.apply(db, row, instance, rev, key, op)

        def student(rev, key, op):
            return controls.learner(db, row, instance, rev, key, op)

        marked = teacher(1, "mark", {"type": "annotate", "address": {"time": 2}, "label": "Посмотри сюда"})
        assert marked["teacherMarks"][0]["label"] == "Посмотри сюда"
        replay = teacher(1, "mark", {"type": "annotate", "address": {"time": 2}, "label": "Посмотри сюда"})
        assert replay["revision"] == marked["revision"] and replay["teacherMarks"] == marked["teacherMarks"]
        with pytest.raises(Failure):
            teacher(1, "mark", {"type": "close"})
        offered = teacher(2, "offer", {"type": "offer_control"})
        assert offered["controller"] == "teacher" and offered["offerControl"]
        device = student(3, "device", {"type": "device", "deviceId": "desktop", "motion": True})
        playing = teacher(4, "play", {"type": "play", "deviceVersion": device["deviceVersion"]})
        assert playing["playing"]
        taken = student(5, "take", {"type": "take_control"})
        assert taken["controller"] == "learner" and not taken["playing"]
        replay = teacher(4, "play", {"type": "play", "deviceVersion": device["deviceVersion"]})
        assert replay["revision"] == taken["revision"] and not replay["playing"]
        with pytest.raises(Failure):
            teacher(5, "late-play", {"type": "play", "deviceVersion": device["deviceVersion"]})
        with pytest.raises(Failure):
            teacher(6, "late-focus", {"type": "focus", "address": {"time": 4}})
        student(6, "learner-play", {"type": "play", "deviceVersion": device["deviceVersion"]})
        closed = teacher(7, "close", {"type": "close"})
        assert not closed["open"] and closed["playing"] and closed["controller"] == "learner"
        selected = student(8, "select", {"type": "select", "address": {"time": 4}})
        cleared = teacher(9, "clear", {"type": "clear_teacher_marks"})
        assert cleared["selection"] == selected["selection"] and not cleared["teacherMarks"]
        switched = student(10, "device2", {"type": "device", "deviceId": "reduced", "motion": False})
        returned = student(11, "return", {"type": "return_control"})
        assert returned["controller"] == "teacher" and not returned["playing"]
        with pytest.raises(Failure):
            teacher(12, "old-device", {"type": "play", "deviceVersion": device["deviceVersion"]})
        assert switched["deviceVersion"] != device["deviceVersion"]
        with pytest.raises(Failure):
            teacher(12, "no-motion", {"type": "play", "deviceVersion": switched["deviceVersion"]})
        teacher(12, "reopen", {"type": "open"})
        student(13, "take-again", {"type": "take_control"})
        slow = student(14, "slow", {"type": "rate", "rate": 0.5})
        assert slow["rate"] == 0.5
        assert controls._position({"position": 1, "playing": True, "startedAt": 10, "rate": 0.5},
                                  instance["public"]["data"], 14) == 3
        with pytest.raises(Failure):
            student(15, "invalid-rate", {"type": "rate", "rate": 2})
        with pytest.raises(Failure):
            teacher(15, "teacher-rate", {"type": "rate", "rate": 1})
        handed = student(15, "hand-back", {"type": "return_control"})
        assert handed["rate"] == 0.5 and handed["controller"] == "teacher"
        student(16, "take-third", {"type": "take_control"})
        device3 = student(17, "motion-again", {"type": "device", "deviceId": "desktop", "motion": True})
        from types import SimpleNamespace

        clock = [100.0]
        monkeypatch.setattr(controls, "time", SimpleNamespace(time=lambda: clock[0]))
        student(18, "play-again", {"type": "play", "deviceVersion": device3["deviceVersion"]})
        clock[0] = 200.0
        delayed = student(19, "late-pause", {"type": "pause", "time": 3})
        assert not delayed["playing"] and delayed["position"] == 3
