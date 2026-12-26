"""A native answer without a grade is reconciled without resending it."""
# ruff: noqa: F811
import pytest

from scripts.learning_lab.fixtures import lab_actors
from services.courses.learning import mastery
from services.courses.storage import connect
from services.courses.tests.test_mastery_binding import (  # noqa: F401
    Provider,
    lab,
    lab_database,
    post,
)


def test_answer_proof_requires_exact_issued_point_and_revision():
    issued = {"path_revision": 3, "map": [{"knowledge_points": [{"id": "point"}]}],
              "pending_question": {"question_id": "question", "knowledge_point_id": "point"}}
    binding = {"provider": "deeptutor", "snapshot": {"state": issued}}
    payload = {"question_id": "question", "nativePointId": "point", "nativePathRevision": 3}
    answer = {"question_id": "question", "knowledge_point_id": "point", "voided": False, "correct": True}
    prove = lambda attempts, p=payload: mastery._answer_proven(p, {"path_revision": 3, "attempts": attempts}, binding)
    assert prove([answer])
    assert not prove([])
    assert not prove([answer, answer])
    assert not prove([{**answer, "knowledge_point_id": "other"}])
    assert not prove([{**answer, "voided": True}])
    assert not prove([{**answer, "correct": None}])
    assert not prove([{**answer, "correct": False, "result": "ungraded"}])
    assert not prove([answer], {**payload, "nativePathRevision": 4})
    assert not prove([answer], {**payload, "nativePointId": "other"})


def test_answer_proof_accepts_only_linked_unchanged_revision_transition():
    from copy import deepcopy

    modules = [{"id": "module", "client_ref": "goal", "objective": "Read",
                "knowledge_points": [{"id": "point", "client_ref": "goal",
                                      "prerequisite_ids": [], "status": "active",
                                      "mastery": 0.1}]}]
    issued = {"path_revision": 5, "map": modules,
              "pending_question": {"question_id": "question", "knowledge_point_id": "point"}}
    binding = {"provider": "deeptutor", "snapshot": {"state": issued}}
    payload = {"question_id": "question", "nativePointId": "point", "nativePathRevision": 5}
    current = {"path_revision": 7, "map": deepcopy(modules), "pending_question": None,
               "attempts": [{"question_id": "question", "knowledge_point_id": "point",
                             "voided": False, "result": "incorrect", "correct": False}],
               "answer_transition": {"command_id": "command", "question_id": "question",
                                     "point_id": "point", "from_revision": 5, "to_revision": 7}}
    current["map"][0]["knowledge_points"][0].update(status="review", mastery=0.2)

    def proven(state, command="command"):
        return mastery._answer_proven(payload, state, binding, command_id=command)

    assert proven(current)
    assert not proven(current, "other")
    assert not proven({**current, "answer_transition": None})
    for field, value in (("question_id", "other"), ("point_id", "other"),
                         ("from_revision", 4), ("to_revision", 8)):
        assert not proven({**current, "answer_transition": {
            **current["answer_transition"], field: value}})
    changed = deepcopy(current)
    changed["map"][0]["objective"] = "Different"
    assert not proven(changed)
    assert not proven({**current, "path_revision": 4})
    assert not proven({**current, "attempts": current["attempts"] * 2})


@pytest.mark.parametrize("recover", [False, True])
def test_graded_revision_transition_records_one_submission(lab, recover):
    from copy import deepcopy

    client, edition, manifest = lab
    enrolled = post(client, "/enrollments", {
        "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    })
    enrolled.raise_for_status()
    eid = enrolled.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    initial = view()
    response = post(client, path + "/turn", {
        "generation": initial["generation"], "actionId": initial["actionId"],
        "questionId": initial["questionId"], "purpose": "answer",
        "text": "10 м", "baseRevision": 0,
    }, initial["version"])
    response.raise_for_status()
    command = response.json()["operationId"]

    def graded():
        result = provider.result()
        state = result["state"]
        state["path_revision"] = 3
        state["map"] = deepcopy(state["map"])
        point = state["map"][0]["knowledge_points"][0]
        point["mastery"] = 0.1
        state["attempts"] = [{"question_id": "private-question",
                              "knowledge_point_id": point["id"], "voided": False,
                              "result": "incorrect", "correct": False}]
        state["answer_transition"] = {"command_id": command, "question_id": "private-question",
                                      "point_id": point["id"], "from_revision": 1,
                                      "to_revision": 3}
        return result

    def turn(binding, **kwargs):
        provider.calls.append(("turn", binding, kwargs))
        return {"status": "requires_review"} if recover else graded()

    def readback(binding, *, command_id):
        assert command_id == command
        provider.calls.append(("recover", binding, command_id))
        return graded()

    provider.turn = turn
    provider.recover = readback
    assert mastery.tick(provider=provider)
    if recover:
        state = view()
        assert state["status"] == "requires_review"
        post(client, path + "/recover", {"generation": state["generation"]},
             state["version"]).raise_for_status()
        assert mastery.tick(provider=provider)
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""",
            (eid,)).fetchone() == (1,)
    assert [call[0] for call in provider.calls].count("turn") == 2
    assert not mastery.tick(provider=provider)


@pytest.mark.parametrize("legacy_confirmed", [False, True])
def test_unverified_answer_reconciles_without_resubmission(lab, legacy_confirmed):
    client, edition, manifest = lab
    enrolled = post(client, "/enrollments", {
        "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    })
    enrolled.raise_for_status()
    eid = enrolled.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    initial = view()
    answer = post(client, path + "/turn", {
        "generation": initial["generation"], "actionId": initial["actionId"],
        "questionId": initial["questionId"], "purpose": "answer",
        "text": "10 м", "baseRevision": 0,
    }, initial["version"])
    answer.raise_for_status()
    operation = answer.json()["operationId"]
    assert mastery.tick(provider=provider)
    assert view()["status"] == "requires_review"
    assert view()["draft"]["text"] == "10 м"
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone() == (0,)
        if legacy_confirmed:
            db.execute("UPDATE learning_mastery_commands SET status='confirmed' WHERE id=%s", (operation,))
            db.execute("""UPDATE learning_mastery_bindings SET status='waiting_input'
                WHERE enrollment=%s""", (eid,))
    state = view()
    assert state["status"] == "requires_review" and state["lastAction"]["status"] == "review"
    assert not state["canRestartRejectedAnswer"]
    denied = post(client, path + "/recover", {"generation": state["generation"], "restart": True}, state["version"])
    assert denied.status_code == 409
    calls = len(provider.calls)
    recovery = post(client, path + "/recover", {"generation": state["generation"]}, state["version"])
    recovery.raise_for_status()

    def recover(binding, *, command_id):
        assert command_id == operation
        provider.calls.append(("recover", binding, command_id))
        result = provider.result()
        result["state"]["attempts"] = [{"question_id": "private-question",
            "knowledge_point_id": provider.modules[0]["knowledge_points"][0]["id"],
            "voided": False, "correct": True}]
        return result

    provider.recover = recover
    assert mastery.tick(provider=provider)
    assert [c[0] for c in provider.calls[calls:]] == ["recover"]
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone() == (1,)
    assert not mastery.tick(provider=provider)


def test_proven_native_rejection_allows_only_explicit_new_generation(lab):
    client, edition, manifest = lab
    enrolled = post(client, "/enrollments", {
        "editionId": edition, "teacherId": lab_actors()["teacher"]["subject_id"],
        "capabilities": [*manifest["requiredCapabilities"], "mastery.v1"],
    })
    enrolled.raise_for_status()
    eid = enrolled.json()["resourceId"]
    path = f"/enrollments/{eid}/mastery"
    view = lambda: client.get("/v2/courses" + path).json()
    provider = Provider()
    assert mastery.tick(provider=provider) and mastery.tick(provider=provider)
    initial = view()

    def reject(binding, **kwargs):
        provider.calls.append(("turn", binding, kwargs))
        return {"status": "requires_review", "answer_receipt": {
            "status": "rejected", "question_id": "private-question"}}

    provider.turn = reject
    answer = post(client, path + "/turn", {
        "generation": initial["generation"], "actionId": initial["actionId"],
        "questionId": initial["questionId"], "purpose": "answer",
        "text": "10 м", "baseRevision": 0,
    }, initial["version"])
    answer.raise_for_status()
    assert mastery.tick(provider=provider)
    state = view()
    assert state["status"] == "requires_review" and state["canRestartRejectedAnswer"]
    assert state["draft"]["text"] == "10 м"
    result = post(client, path + "/recover", {"generation": state["generation"], "restart": True}, state["version"])
    result.raise_for_status()
    after = view()
    assert after["generation"] > state["generation"]
    assert after["recoveryDraft"]["text"] == "10 м"
    with connect() as db:
        assert db.execute("""SELECT count(*) FROM learning_submissions s
            JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s""", (eid,)).fetchone() == (0,)
        assert db.execute("""SELECT count(*) FROM learning_mastery_events ev
            JOIN learning_mastery_bindings b ON b.id=ev.binding
            WHERE b.enrollment=%s AND ev.type='answer_rejected'""", (eid,)).fetchone() == (1,)
