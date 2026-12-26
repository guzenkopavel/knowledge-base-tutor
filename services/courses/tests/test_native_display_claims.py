"""Native display claims are checked against actual receipt parts."""

from services.courses.engine.deeptutor.display_claims import display_claim_projection
from services.courses.engine.deeptutor.mastery import _id, _visible_events


def test_unshown_or_different_view_cannot_be_claimed():
    claim = "Я открыл визуализацию движения тележки для задачи F2."
    shown = {"type": "object", "active": True, "status": "shown", "goal": "F1",
             "template": "physics.ruler@1", "shownParts": ["ruler"]}
    assert "не подтверждён" in display_claim_projection(claim, [shown], "ru")
    assert "не подтверждён" in display_claim_projection(claim, [shown | {"goal": "F2", "active": False}], "ru")
    assert "не подтверждён" in display_claim_projection(claim, [shown | {"goal": "F2", "status": None}], "ru")
    assert "не подтверждён" in display_claim_projection(claim, [shown | {
        "goal": "other", "sourceId": "learning-demo:F2-ruler"}], "ru")
    assert display_claim_projection(claim, [shown | {"goal": "F2"}], "ru") == claim
    assert "не подтверждён" in display_claim_projection("Я открыл график для F1.", [shown], "ru")
    assert "не подтверждён" in display_claim_projection("Я открыл график для F1.", [shown | {
        "panels": ["position"], "template": "physics.compare@1"}], "ru")
    assert display_claim_projection("Я открыл график для F1.", [shown | {"shownParts": ["position"]}], "ru") == (
        "Я открыл график для F1.")
    assert display_claim_projection("Я могу открыть график. Что посмотрим?", [], "ru") == (
        "Я могу открыть график. Что посмотрим?")


def test_projection_checks_split_text_without_changing_private_journal():
    fragments = ["Я открыл ", "визуализацию движения ", "тележки для задачи ", "F2."]
    events = [{"event_id": str(i), "type": "content", "data": {
        "command_id": _id("b", "command", "c"), "turn_id": "turn", "text": text,
        "display_receipts": []}} for i, text in enumerate(fragments)]
    data = {"commands": {"c": {"status": "ready"}}, "events": events}
    visible = _visible_events("b", data)
    assert len(visible) == 1
    assert visible[0]["data"]["text"] == "[Показ материала не подтверждён.]"
    assert "display_receipts" not in visible[0]["data"]
    assert visible[0]["data"]["display_checked"] is True
    assert "".join(e["data"]["text"] for e in data["events"]) == "".join(fragments)


def test_legacy_claims_are_read_only_and_questions_remain():
    texts = ["Я открыл ", "график. Что показывает ось?", "Я открыл график?"]
    events = [{"event_id": str(i), "type": "content", "data": {
        "command_id": _id("b", "command", "c"), "turn_id": "turn", "text": text}}
        for i, text in enumerate(texts)]
    events.append({"event_id": "learner", "type": "learner", "data": {"text": "Я открыл график."}})
    data = {"commands": {"c": {"status": "ready"}}, "events": events}
    visible = _visible_events("b", data)
    assert visible[0]["data"]["text"] == "[Показ материала не подтверждён.] Что показывает ось?Я открыл график?"
    assert visible[-1]["data"]["text"] == "Я открыл график."
    assert events[0]["data"]["text"] == texts[0]
