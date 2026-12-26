"""Private, pinned DeepTutor SDK bridge. Run only in the provider sandbox.

The stdout pipe is private to the adapter. Never log its contents.
"""
import json
import sys

from deeptutor.learning.models import (
    LearningProgress,
    MasteryInteraction,
    TopicMetadata,
    TopicSource,
)
from deeptutor.learning.storage import LearningStore


def main(request):
    store = LearningStore()
    if request["op"] == "export":
        progress = store.load(request["path"])
        topic = store.get_topic(request["path"], progress=progress) if progress else None
        if not progress or not topic:
            raise ValueError("missing_path")
        with store.transaction(request["path"]) as tx:
            interaction = tx.active_interaction()
        # Do not copy conversations, learner profile, answers, explanations or
        # historical evidence. Only the one outstanding card needs its key.
        fields = ("name", "modules", "current_module_id", "current_stage", "current_kp_index",
                  "mastery_levels", "qualitative_mastery", "knowledge_types", "repetition_states",
                  "review_queue", "desired_retention", "review_strategy", "deferred_objectives")
        data = progress.model_dump(mode="json", include=set(fields))
        data["quiz_attempts"] = [a.model_dump(mode="json", include={
            "question_id", "knowledge_point_id", "module_id", "is_correct", "result",
            "independent", "assistance_used", "voided", "completes_question_id",
        }) for a in progress.quiz_attempts]
        data["learning_evidence"] = [e.model_dump(mode="json", include={
            "evidence_id", "question_id", "knowledge_point_id", "timestamp", "source",
            "assessment_type", "result", "quality", "hints_used", "attempt_count", "confidence",
            "assessment_scope",
        }) for e in progress.learning_evidence]
        data["pending_question"] = progress.pending_question.model_dump(mode="json") if progress.pending_question else None
        if interaction:
            if interaction.status.value not in {"registered", "awaiting_input"}:
                raise ValueError("unresolved_interaction")
            interaction = interaction.model_copy(update={"session_id": "", "turn_id": "",
                                                          "user_answer": "", "answers": {}, "result": {}})
        return {"progress": data, "topic": topic.model_dump(mode="json"),
                "interaction": interaction.model_dump(mode="json") if interaction else None}
    if request["op"] != "import":
        raise ValueError("invalid_operation")
    path = request["path"]
    capsule = request["capsule"]
    if store.exists(path):
        current = main({"op": "export", "path": path})
        expected = json.loads(json.dumps(capsule))
        expected["topic"]["metadata"]["path_id"] = path
        for value in (current["topic"], expected["topic"]):
            value["metadata"].pop("updated_at", None)
        if expected.get("interaction"):
            expected["interaction"]["path_id"] = path
        for value in (current.get("interaction"), expected.get("interaction")):
            if value:
                value.pop("updated_at", None)
        for key in ("progress", "topic", "interaction"):
            if current[key] != expected[key]:
                raise ValueError("conflict_" + key)
        return {"path": path}
    topic = capsule["topic"]
    metadata = TopicMetadata.model_validate(topic["metadata"]).model_copy(update={"path_id": path})
    sources = [TopicSource.model_validate(s) for s in topic["sources"]]
    progress = LearningProgress.model_validate({**capsule["progress"], "book_id": path})
    interaction = capsule.get("interaction")
    if interaction:
        interaction = MasteryInteraction.model_validate({**interaction, "path_id": path,
            "interaction_id": interaction["interaction_id"]})
    # One SDK transaction creates the topic and the outstanding interaction.
    with store.transaction(path, create=True) as tx:
        tx.progress = progress
        tx.put_topic(metadata, sources)
        if interaction:
            tx.put_interaction(interaction)
        tx.touch()
        tx.emit("topic.imported", {"source": "persea_transfer"})
    return {"path": path}


if __name__ == "__main__":
    try:
        print(json.dumps(main(json.load(sys.stdin)), ensure_ascii=False))
    except Exception as exc:  # noqa: BLE001 - private values must not reach stderr
        code = str(exc) if isinstance(exc, ValueError) else "worker_error"
        if code in {"conflict_progress", "conflict_topic", "conflict_interaction"}:
            print(code, file=sys.stderr)
        sys.exit(1)
