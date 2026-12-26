"""Read-only native clock projection and planner date boundaries."""
# ruff: noqa: F811 - imported pytest fixture

import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.courses.engine.deeptutor.mastery import (
    MasteryRejected,
    _assessment_guidance,
    _native_schedule,
)
from services.courses.engine.deeptutor.mastery_gateway import (
    _append_assessment_guidance,
)
from services.courses.learning import plan
from services.courses.tests.test_mastery_transport import native, quiz  # noqa: F401


def test_schedule_never_starts_a_runtime_for_an_unfinished_journal(tmp_path, monkeypatch):
    from scripts.learning_lab.mastery_probe import synthetic_guard
    from services.courses.engine.deeptutor import mastery

    guard = synthetic_guard()
    adapter = mastery.MasteryAdapter(tmp_path, guard=guard)
    folder = tmp_path / mastery._digest("binding")
    folder.mkdir()
    journal = folder / "journal.json"
    journal.write_text(json.dumps({"path_id": "topic", "guard_identity": guard.identity(),
                                   "keep_alive": True, "commands": {"c": {"status": "unknown"}}}))
    before = journal.read_bytes()
    monkeypatch.setattr(mastery, "runtime", lambda *a, **kw: pytest.fail("runtime started"))
    with pytest.raises(RuntimeError, match="mastery_binding_busy"):
        adapter.read_schedule("binding")
    assert journal.read_bytes() == before


@pytest.fixture
def clock_launcher(monkeypatch):
    """Inject a clock only into the isolated test process, leaving the provider intact."""
    original = subprocess.Popen

    def launch(argv, *args, **kwargs):
        scripts = [i for i, arg in enumerate(argv) if str(arg).endswith("/supervise.py")]
        if scripts:
            argv = list(argv)
            index = scripts[0]
            home = Path(kwargs["cwd"])
            wrapper = home / "test_clock_supervise.py"
            wrapper.write_text(
                "import runpy, time\n"
                "from pathlib import Path\n"
                "from deeptutor.api.routers import mastery_path\n"
                "class Clock:\n"
                "    def time(self):\n"
                "        p = Path.home() / 'test-clock'\n"
                "        return float(p.read_text()) if p.exists() else time.time()\n"
                "    def __getattr__(self, name): return getattr(time, name)\n"
                "mastery_path.time = Clock()\n"
                f"runpy.run_path({str(argv[index])!r}, run_name='__main__')\n"
            )
            argv[index] = str(wrapper)
        return original(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)


def test_native_topic_clock_through_adapter(clock_launcher, native):
    from services.courses.engine.deeptutor import mastery

    adapter, server, point, _, _ = native
    for index in range(4):
        quiz(server, point)
        start = adapter.turn("binding", command_id=f"start-{index}", content="Дай задачу.")
        q = start["state"]["pending_question"]
        answer = adapter.turn("binding", command_id=f"answer-{index}", content="",
                              mastery_answer={"question_id": q["question_id"], "text": "1,67 м/с"})
        assert answer["status"] == "ready"
        if answer["state"]["native_schedule"]["reviews"]:
            break
    before = adapter.read("binding")["state"]
    reviews = before["native_schedule"]["reviews"]
    assert reviews, (before["attempts"], before["map"], before["native_schedule"])
    due = datetime.fromisoformat(reviews[0]["due_at"]).timestamp()
    home = adapter.root / mastery._digest("binding") / "tutor"
    clock = home / "test-clock"
    journal = home.parent / "journal.json"
    journal_before = journal.read_bytes()
    clock.write_text(str(due - 1))
    early = adapter.read_schedule("binding")
    clock.write_text(str(due + 1))
    late = adapter.read_schedule("binding")
    assert journal.read_bytes() == journal_before
    # Read the actual topic revision as well as the schedule at each time.
    clock.write_text(str(due - 1))
    early_state = adapter.read("binding")["state"]
    clock.write_text(str(due + 1))
    late_state = adapter.read("binding")["state"]
    assert early_state["path_revision"] == late_state["path_revision"] == before["path_revision"]
    assert early_state["native_schedule"] == early and late_state["native_schedule"] == late
    assert early["next"]["action"] != late["next"]["action"]
    assert not early["reviews"][0]["due"]
    assert late["reviews"][0]["due"]


def test_native_clock_changes_next_and_review_without_a_revision():
    root = Path.home() / ".local/share/persea-deeptutor"
    if not (root / "venv/bin/python").exists():
        pytest.skip("Pinned DeepTutor runtime is unavailable")
    program = """
import json
from deeptutor.learning import policy
from deeptutor.learning.models import (
    KnowledgePoint, KnowledgeType, LearningModule, LearningProgress, RepetitionState, ReviewTask,
)
from deeptutor.api.routers.mastery_path import _review_queue
kp = KnowledgePoint(id="kp", name="Motion", type=KnowledgeType.MEMORY, module_id="m")
p = LearningProgress(book_id="b", modules=[LearningModule(id="m", name="M", order=0, knowledge_points=[kp])])
p.knowledge_types["kp"] = KnowledgeType.MEMORY
p.mastery_levels["kp"] = 0.95
p.review_queue = [ReviewTask(id="r", knowledge_point_id="kp", knowledge_type=KnowledgeType.MEMORY,
    due_at=1001, priority=1, state=RepetitionState(next_review_at=1001))]
def read(now):
    return {"path_revision": 1, "next": policy.next_objective(p, now=now).to_dict(),
            "reviews": _review_queue(p, now=now)}
before, due = read(1000), read(1002)
p.review_queue[0].due_at = 1004
rescheduled = read(1002)
p.review_queue = []
completed = read(1005)
p.review_queue = [ReviewTask(id="r2", knowledge_point_id="kp", knowledge_type=KnowledgeType.MEMORY,
    due_at=1006, priority=1, state=RepetitionState(next_review_at=1006))]
next_cycle = read(1007)
print(json.dumps([before, due, rescheduled, completed, next_cycle]))
"""
    env = {**os.environ, "PYTHONPATH": str(root / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    run = subprocess.run([str(root / "venv/bin/python"), "-B", "-c", program], env=env,
                         capture_output=True, text=True, check=True, timeout=30)
    topics = json.loads(run.stdout)
    projected = [_native_schedule("binding", t, {"kp"}, {"m"}) for t in topics]
    assert [p["next"]["action"] for p in projected] == ["complete", "review", "complete", "complete", "review"]
    assert [t["path_revision"] for t in topics] == [1] * 5
    assert not projected[0]["reviews"][0]["due"] and projected[1]["reviews"][0]["due"]
    assert projected[0]["reviews"][0]["id"] == projected[2]["reviews"][0]["id"]
    assert projected[0]["reviews"][0]["due_at"] != projected[2]["reviews"][0]["due_at"]
    assert projected[3]["reviews"] == []
    assert projected[4]["reviews"][0]["id"] != projected[0]["reviews"][0]["id"]


def test_plan_tasks_keep_review_cycles_and_four_dates_separate(monkeypatch):
    expires = "2030-01-07T12:00:00+00:00"
    proof = SimpleNamespace(accepted=True, expires=expires, observationId="obs", decisionRevision=1)
    goal = {"title": "Путь", "criteria": ["distance"], "requirement": {"id": "req"}}
    manifest = {"title": "Физика", "profile": {"id": "physics-intro"},
                "goals": {"measure": goal}, "criteria": {"distance": {"action": "Путь"}},
                "steps": {}}
    record = SimpleNamespace(manifest=manifest, enrollment={"id": "e", "stage": "complete"}, rows=[])
    monkeypatch.setattr(plan.progress, "_read", lambda *_: {"e": record})
    monkeypatch.setattr(plan.progress, "_sources", lambda *_: {})
    skill = SimpleNamespace(history=[proof])
    monkeypatch.setattr(plan.progress, "score", lambda *_: [
        SimpleNamespace(requirementId="req", criteria=[skill])])
    snapshot = {"state": {"map": [{"knowledge_points": [{"id": "p", "client_ref": "measure"}]}],
        "native_schedule": {"reviews": [{"id": "r", "point_id": "p",
            "due_at": "2030-01-08T10:00:00+00:00", "due": False}]}}}

    class Cursor:
        def execute(self, query, args):
            assert "learning_mastery_bindings" in query and args == (["e"],)
            return self

        def fetchall(self):
            return [("e", "binding", 1, snapshot)]

    rules = {"items": [{"id": "review", "minutes": 10, "mode": "screen"}]}
    tasks = lambda: list(plan._tasks(Cursor(), None, rules, datetime(2030, 1, 1, tzinfo=UTC)))
    first = tasks()[0]
    assert first["decisionExpiresAt"] == expires
    assert first["nativeReviewAt"] == "2030-01-08T10:00:00+00:00"
    assert first["deadlineAt"] is None
    prefs = {"timezone": "UTC", "dailyLimit": 60, "postponed": [], "windows": [
        {"start": "2030-01-07T10:00:00+00:00", "minutes": 10, "modes": ["screen"]},
        {"start": "2030-01-08T10:00:00+00:00", "minutes": 10, "modes": ["screen"]},
        {"start": "2030-01-09T10:00:00+00:00", "minutes": 10, "modes": ["screen"]},
    ]}
    now = datetime(2030, 1, 1, tzinfo=UTC)
    scheduled = plan.schedule(prefs, [first], ["23:00", "07:00"], now)["items"][0]
    assert scheduled["start"] == "2030-01-08T10:00:00+00:00"
    snapshot["state"]["native_schedule"]["reviews"] = []
    assert tasks() == []  # Expiry alone does not recreate a skipped review.
    snapshot["state"]["native_schedule"]["reviews"] = [
        {"id": "r", "point_id": "p", "due_at": "2030-01-09T10:00:00+00:00", "due": False}]
    second = tasks()[0]
    assert second["id"] != first["id"]
    prefs["postponed"] = [first["id"]]
    scheduled = plan.schedule(prefs, [second], ["23:00", "07:00"], now)["items"][0]
    assert scheduled["start"] == "2030-01-09T10:00:00+00:00"
    snapshot["state"]["native_schedule"]["reviews"] = []
    assert tasks() == []
    snapshot["state"]["native_schedule"]["reviews"] = [
        {"id": "r2", "point_id": "p", "due_at": "2030-01-10T10:00:00+00:00", "due": False}]
    assert tasks()[0]["id"] not in {first["id"], second["id"]}


def test_guidance_is_bounded_data_and_does_not_confirm_work():
    guidance = {"revision": "a" * 64,
        "openCriteria": [{"criterionId": "unit", "action": "Назвать единицу",
                          "reasonCode": "partial", "assistancePolicy": "unassisted"}],
        "confirmedCriteria": ["number"],
        "repeatRecommendations": [{"criterionId": "number", "dueAt": "2030-01-08T10:00:00+00:00"}]}
    assert _assessment_guidance(guidance) == guidance
    missing_unit = {**guidance, "openCriteria": [{**guidance["openCriteria"][0], "reasonCode": "missing_unit"}]}
    assert _assessment_guidance(missing_unit) == missing_unit
    body = {"messages": [{"role": "user", "content": "Продолжить"}]}
    _append_assessment_guidance(body, SimpleNamespace(lesson_assessment_guidance=guidance))
    assert body["messages"][0]["content"] == "Продолжить"
    assert "recommendation, not proof" in body["messages"][-1]["content"]
    for bad in (
        {**guidance, "revision": "not-a-digest"},
        {**guidance, "confirmedCriteria": ["unit"]},
        {**guidance, "repeatRecommendations": [{"criterionId": "other", "dueAt": "2030-01-08T10:00:00Z"}]},
        {**guidance, "repeatRecommendations": [{"criterionId": "number", "dueAt": "2030-01-08"}]},
        {**guidance, "openCriteria": [{**guidance["openCriteria"][0], "answer": "hidden"}]},
    ):
        with pytest.raises(MasteryRejected, match="invalid_assessment_guidance"):
            _assessment_guidance(bad)
