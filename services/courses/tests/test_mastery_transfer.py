"""Real isolated native transfer, with a scripted provider and no inference."""
# ruff: noqa: F811 - imported pytest fixture
import json
import shutil
from dataclasses import replace

import pytest

from services.courses.engine.deeptutor import mastery, mastery_transfer
from services.courses.engine.deeptutor.guard import GuardDenied
from services.courses.learning.portable_mastery import PortableProvider
from services.courses.tests.test_mastery_transport import native, quiz  # noqa: F401


def test_return_schedule_preserves_review_identity_and_date():
    from services.courses.engine.deeptutor.mastery_transfer import (
        _schedule_after_submission,
    )

    review = {"id": "review", "point_id": "point", "due_at": "2026-12-01T00:00:00+00:00", "due": False}
    expected = {"next": None, "reviews": [review]}
    current = {"next": {"action": "teach", "point_id": "point", "module_id": "module"},
               "reviews": [{**review, "due": True}]}
    assert _schedule_after_submission(current, expected)
    for change in ({"id": "other"}, {"point_id": "other"}, {"due_at": "2026-12-02T00:00:00+00:00"}):
        assert not _schedule_after_submission({**current, "reviews": [{**review, **change}]}, expected)
    assert not _schedule_after_submission({**current, "reviews": [review, review]}, expected)
    assert not _schedule_after_submission({**current, "next": {**current["next"], "action": "answer_pending"}}, expected)


def test_native_transfer_preserves_pending_without_disclosing_key(native, monkeypatch):
    adapter, server, point, _, topic = native
    monkeypatch.setenv("COURSES_PILOT", "1")
    monkeypatch.setenv("COURSES_SERVER_A", "isolated-test-secret")
    adapter.guard = replace(adapter.guard, scope=("a", "tenant", "learner"))
    adapter.create("source-binding", topic)
    journal = json.loads((adapter.root / mastery._digest("source-binding") / "journal.json").read_text())
    point = journal["path_id"] + "_m0_kp0"
    server = mastery._LIVE[str(adapter.root / mastery._digest("source-binding"))][1][2]
    quiz(server, point)
    first = adapter.turn("source-binding", command_id="start", content="Дай задачу.")
    assert first["state"]["pending_question"]
    exported = adapter.export_state("source-binding")
    assert "1,67" not in json.dumps(exported, ensure_ascii=False)
    assert "expected_answer" not in json.dumps(exported)
    worker = mastery_transfer._worker
    lost = False

    def lose_import_ack(adapter, folder, request):
        nonlocal lost
        result = worker(adapter, folder, request)
        if request["op"] == "import" and not lost:
            lost = True
            raise OSError("lost_ack")
        return result

    monkeypatch.setattr(mastery_transfer, "_worker", lose_import_ack)
    with pytest.raises(OSError, match="lost_ack"):
        adapter.import_state("new-binding", topic, exported, command_id="import")
    restored = adapter.import_state("new-binding", topic, exported, command_id="import")
    assert restored == exported
    assert adapter.read("new-binding")["state"]["pending_question"] == first["state"]["pending_question"]
    assert adapter.import_state("new-binding", topic, exported, command_id="import") == exported
    # The new runtime can grade the preserved question with the original
    # workspace gone. Replaying the import must not roll back that answer.
    old_dir = adapter.root / mastery._digest("source-binding")
    mastery._close(str(old_dir))
    shutil.rmtree(old_dir)
    qid = exported["pending_question"]["question_id"]
    result = adapter.turn("new-binding", command_id="answer", content="",
                          mastery_answer={"question_id": qid, "text": "1,67 м/с"})
    assert len(result["state"]["attempts"]) == 1
    assert adapter.import_state("new-binding", topic, exported, command_id="import") == exported
    assert len(adapter.read("new-binding")["state"]["attempts"]) == 1
    with pytest.raises(mastery.MasteryRejected, match="delta"):
        adapter.import_state("other", topic, {**exported, "attempts": ["wrong"]}, command_id="import")
    adapter.guard = replace(adapter.guard, scope=("a", "tenant", "other"))
    with pytest.raises(GuardDenied, match="capsule"):
        adapter.import_state("other", topic, exported, command_id="import")


def test_linked_portable_submission_and_native_return(native, monkeypatch):
    adapter, _, _, _, topic = native
    monkeypatch.setenv("COURSES_PILOT", "1")
    monkeypatch.setenv("COURSES_SERVER_A", "isolated-test-secret")
    adapter.guard = replace(adapter.guard, scope=("a", "tenant", "learner"))
    from scripts.learning_lab.programs import mastery_programs

    manifest = mastery_programs()["mobile-appsec"]
    topic = {**topic, "objectives": [
        {"id": k, "title": manifest["goals"][k]["title"],
         "prerequisite_ids": manifest["goals"][k]["prerequisites"]}
        for k in ("privacy", "retain", "dispatch")
    ]}
    created = adapter.create("source", topic)
    assert created["status"] == "ready"
    journal = json.loads((adapter.root / mastery._digest("source") / "journal.json").read_text())
    server = mastery._LIVE[str(adapter.root / mastery._digest("source"))][1][2]
    point = next(iter(journal["native_refs"]))
    quiz(server, point)
    first = adapter.turn("source", command_id="start", content="Дай задачу.")
    exported = adapter.export_state("source")
    qid = first["state"]["pending_question"]["question_id"]
    point_id = exported["active_point_id"]
    criteria = sorted(manifest["steps"]["proposal"]["criteria"])
    link = {"native_question_id": qid, "point_id": point_id, "goal_id": "privacy",
            "review_step": "proposal", "placement_id": "proposal-prompt", "variant_id": "A-17",
            "variant_revision": manifest["steps"]["proposal"]["variant"]["revision"], "criteria": criteria,
            "criterion_revisions": {k: manifest["criteria"][k]["criterion"]["revision"] for k in criteria}}
    links = {qid: link}
    portable = PortableProvider(adapter.root, guard=adapter.guard, manifest=manifest, links=links)
    assert portable.import_state("portable", topic, exported, command_id="move") == exported
    with pytest.raises(mastery.MasteryRejected, match="portable_action_unlinked"):
        portable.turn("portable", command_id="generic", content="Продолжим.")
    with pytest.raises(mastery.MasteryRejected, match="portable_question_unlinked"):
        portable.turn("portable", command_id="foreign", content="",
                      mastery_answer={"question_id": "foreign", "text": "ответ"})
    for change in (
        {"native_question_id": "foreign"}, {"point_id": "foreign"}, {"goal_id": "dispatch"},
        {"review_step": "transfer"}, {"placement_id": "transfer-prompt"},
        {"variant_id": "report"}, {"variant_revision": 2},
        {"criteria": criteria[:-1]}, {"criteria": [*criteria, "foreign"]},
        {"criterion_revisions": {**link["criterion_revisions"], "visibility": 999}},
    ):
        portable.links = {qid: {**link, **change}}
        with pytest.raises(mastery.MasteryRejected, match="portable_question_unlinked"):
            portable.turn("portable", command_id="tampered", content="",
                          mastery_answer={"question_id": qid, "text": "ответ"})
    portable.links = links
    assert portable.export_state("portable") == exported
    answer = {"question_id": qid, "text": "1,67 м/с"}
    result = portable.turn("portable", command_id="answer", content="", mastery_answer=answer)
    assert result["state"]["attempts"][-1]["result"] is None
    assert portable.turn("portable", command_id="answer", content="", mastery_answer=answer) == result
    delta = portable.export_state("portable")
    assert "1,67" not in json.dumps(delta, ensure_ascii=False)
    old_dir = adapter.root / mastery._digest("source")
    mastery._close(str(old_dir))
    shutil.rmtree(old_dir)
    restored = adapter.import_state("returned", topic, delta, command_id="return")
    assert restored == delta
    assert adapter.export_state("returned") == delta
    assert adapter.read("returned")["state"]["pending_question"] is None
    assert len(adapter.read("returned")["state"]["attempts"]) == 1
    snapshot = adapter._snapshot

    def changed_schedule(binding, *args, **kwargs):
        state, topic = snapshot(binding, *args, **kwargs)
        if binding == "tampered-return":
            state["native_schedule"]["reviews"].append({"id": "foreign", "point_id": exported["active_point_id"],
                "due_at": "2026-12-02T00:00:00+00:00", "due": False})
        return state, topic

    monkeypatch.setattr(adapter, "_snapshot", changed_schedule)
    with pytest.raises(mastery.MasteryRejected, match="readback_mismatch"):
        adapter.import_state("tampered-return", topic, delta, command_id="tampered-return")
    tampered = json.loads(json.dumps(delta))
    tampered["delta"][0]["receipt"]["criteria"] = ["other"]
    with pytest.raises(mastery.MasteryRejected, match="delta"):
        adapter.import_state("bad", topic, tampered, command_id="return")
