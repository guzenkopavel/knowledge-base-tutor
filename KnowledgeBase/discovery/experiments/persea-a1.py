"""DeepTutor 37d9d984. Offline exercise using temporary, synthetic data."""
import os
from tempfile import TemporaryDirectory


def main():
    from pathlib import Path
    from fastapi import FastAPI
    from pydantic import ValidationError
    from deeptutor.api.contracts.turn_protocol import StartTurnCommand
    from deeptutor.services.memory import paths
    from deeptutor.services.memory.store import MemoryStore
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import mastery_path
    from deeptutor.learning.models import PendingQuestion
    from deeptutor.learning.scheduler import SpacedRepetitionScheduler
    from deeptutor.learning.service import LearningService
    from deeptutor.learning.policy import is_assessed_mastered

    # Isolate all writes, including the synthetic memory files.
    for slot in paths.L3_SLOTS:
        file = paths.l3_file(slot)
        if not file.resolve().is_relative_to(Path(os.environ["DEEPTUTOR_HOME"]).resolve()):
            raise RuntimeError("Unexpected memory directory")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("sample-" + slot, encoding="utf-8")
    snapshot = MemoryStore().read_l3_concat()
    assert all("sample-" + slot in snapshot for slot in paths.L3_SLOTS)
    print("L3 concatenation", len(paths.L3_SLOTS))
    app = FastAPI()
    app.include_router(mastery_path.router, prefix="/api/mastery-paths")
    url = "/api/mastery-paths/topics"
    topic = {
        "name": "A1 requests",
        "goal": "Make a polite request, then specify quantity",
        "modules": [
            {"name": scene, "knowledge_points": [{"name": skill, "type": "procedure"}]}
            for scene, skill in [("Cafe", "Make a request"), ("Hotel", "Specify quantity")]
        ],
    }
    with TestClient(app) as client:
        response = client.post(url, json=topic)
        response.raise_for_status()
        path = response.json()["path_id"]
        scheduler = SpacedRepetitionScheduler()
        for i, (item, reply, hint) in enumerate([
            ("tea", "Can I have tea, please?", True),
            ("water", "Can I have water, please?", False),
            ("a towel", "Can I have a towel, please?", False),
            ("soap", "Can I have soap, please?", False),
            ("a key", "Could I get a key, please?", False),
        ]):
            # Reopen the same path across two simulated sessions.
            service = LearningService()
            point = service.get_or_create(path).modules[0].knowledge_points[0]
            session = "cafe" if i < 2 else "hotel"
            qid = f"request_{i}"
            question = PendingQuestion(
                question_id=qid, knowledge_point_id=point.id,
                prompt=f"Ask for {item} politely.", question_type="short",
                expected_answer=f"Can I have {item}, please?", assistance_used=hint,
            )
            _, card, _ = service.register_question(path, question, session_id=session)
            qid = card.interaction_id
            wire = dict(type="start_turn", protocol_version="2.0", workspace_mode="mastery_path",
                        mastery_session_mode="study", mastery_path_id=path, session_id=session,
                        content=reply, memory_references=[],
                        mastery_answer={"question_id": qid, "text": reply})
            StartTurnCommand.model_validate(wire)
            try:
                StartTurnCommand.model_validate(dict(wire, mastery_answer={
                    **wire["mastery_answer"], "assistance_used": hint,
                }))
            except ValidationError as error:
                assert any(e["type"] == "extra_forbidden" for e in error.errors())
            else:
                raise AssertionError("Recheck support for assistance in the wire protocol")
            service.mark_question_awaiting(path, interaction_id=qid, session_id=session)
            service.record_question_answer(path, reply, interaction_id=qid, session_id=session)
            kwargs = dict(answer=reply, question_id=qid, session_id=session, scheduler=scheduler)
            progress, result, replay = service.grade_interaction(path, **kwargs)
            assert not replay
            again, _, replay = service.grade_interaction(path, **kwargs)
            assert replay and len(again.quiz_attempts) == len(progress.quiz_attempts)
            independent = result.result["independent"]
            correct = result.result["is_correct"]
            level = progress.mastery_levels[point.id]
            mastered = is_assessed_mastered(progress, point)
            assert independent == (not hint) and correct == (i != 4)
            assert len(progress.quiz_attempts) == i + 1
            assert round(level, 3) == [0, 0.5, 0.8, 1, 0.714][i]
            assert mastered == (i >= 3)
            print(qid, correct, independent, round(level, 3), mastered)
        progress, _ = service.repair_question(
            path, qid, action="void", reason="Valid alternative excluded by narrow key",
            scheduler=scheduler, session_id=session,
        )
        assert progress.quiz_attempts[-1].voided and progress.mastery_levels[point.id] == 1
        second = progress.modules[1].knowledge_points[0]
        question = PendingQuestion(
            question_id="quantity", knowledge_point_id=second.id,
            prompt="Two towels, please. How many?", expected_answer="2", question_type="short",
        )
        _, card, _ = service.register_question(path, question, session_id=session)
        service.mark_question_awaiting(path, interaction_id=card.interaction_id, session_id=session)
        service.record_question_answer(path, "2", interaction_id=card.interaction_id, session_id=session)
        progress, result, _ = LearningService().grade_interaction(
            path, answer="2", question_id=card.interaction_id, session_id=session, scheduler=scheduler,
        )
        assert result.result["is_correct"] and progress.mastery_levels[second.id] == 0.5
        saved = client.get(url + "/" + path).json()
        counts = saved["map"]["counts"]
        assert counts["mastered"] == 1 and counts["learning"] == 1 and counts["total"] == 2
        assert any(r["knowledge_point_id"] == point.id for r in saved["reviews"])
        print("readback", counts, "reviews", len(saved["reviews"]))


if __name__ == "__main__":
    with TemporaryDirectory() as root:
        os.environ["DEEPTUTOR_HOME"] = root
        main()
