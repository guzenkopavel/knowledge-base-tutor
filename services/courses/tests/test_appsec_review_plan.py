"""AC-39 plan projection after an AppSec criterion review, without a database."""

from scripts.learning_lab import programs
from services.courses.learning import plan, progress


def test_appsec_review_replans_only_unconfirmed_homework_criteria():
    manifest = programs.mastery_programs()["mobile-appsec"]
    record = progress.RecordSet({"id": "enrollment"}, manifest, [], 0, {})
    task = next(t for t in programs.seed()["schedule"]["items"] if t["id"] == "worksheet")
    criteria = manifest["steps"]["homework"]["criteria"]
    for criterion in criteria:
        record.rows.append({"submission": "submission", "criterion": criterion,
            "revision": 1, "latest": 1, "observation": criterion, "status": "current",
            "decision": {"level": "complete", "assistance": []}})
    for status in ("queued", "sent", "unknown", "review"):
        result = plan.homework(record, task, (2, "submission", status))
        assert result["state"] == "waiting" and result["minutes"] == 0
    record.rows[0]["status"] = "disputed"
    assert plan.homework(record, task, (2, "submission", "confirmed"))["state"] == "waiting"
    record.rows[0].update(status="current", decision={"level": "partial", "assistance": []})
    correction = plan.homework(record, task, (2, "submission", "confirmed"))
    assert correction["state"] == "correction"
    minutes = manifest["steps"]["homework"]["minutes"]
    assert correction["minutes"] == (minutes + len(criteria) - 1) // len(criteria)
    assert correction["deadlineAt"] == task["external_due"]
    assert manifest["criteria"][criteria[0]]["action"] in correction["reason"]
    assert all(manifest["criteria"][c]["action"] not in correction["reason"] for c in criteria[1:])
    record.rows[0]["decision"]["level"] = "complete"
    complete = plan.homework(record, task, (2, "submission", "confirmed"))
    assert complete["state"] == "complete" and complete["minutes"] == 0
