"""Exercise native outline previews and lost receipts without model inference.

PYTHONPATH=. .venv/bin/python -B scripts/learning_lab/mastery_revision_probe.py
"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor import mastery_revision
from services.courses.engine.deeptutor.mastery import MasteryAdapter


def main():
    with TemporaryDirectory(prefix="persea-revision-probe-") as folder:
        adapter = MasteryAdapter(Path(folder), guard=synthetic_guard("authoring"))
        created = adapter.create("revision", {"title": "Ф6", "objectives": [
            {"id": "path", "title": "Путь"}, {"id": "time", "title": "Время"},
            {"id": "speed", "title": "Скорость", "prerequisite_ids": ["path", "time"]}]})
        state = created["state"]
        order = [m["id"] for m in state["map"]]
        point = state["map"][0]["knowledge_points"][0]["id"]
        invoke, writes = mastery_revision._invoke, []

        def lose_receipt(path, request):
            result = invoke(path, request)
            assert result["success"], result
            writes.append(request["action"])
            raise OSError("simulated lost receipt")

        with patch.object(mastery_revision, "_invoke", lose_receipt):
            first = adapter.revise("revision", session_ref="one", command_id="p1",
                action="preview", modules=[{"module_id": order[0], "rewrite": [
                    {"knowledge_point_id": point, "name": "Пройденный путь"}]}])
        assert first["status"] == "unknown"
        first = adapter.recover_revision("revision", session_ref="one", command_id="p1")
        second = adapter.revise("revision", session_ref="one", command_id="p2",
                                action="preview", module_order=[order[1], order[0], order[2]])
        assert first["status"] == second["status"] == "confirmed"
        assert first["receipt"]["base_revision"] == second["receipt"]["base_revision"]
        assert adapter.read("revision")["state"]["path_revision"] == state["path_revision"]
        try:
            adapter.revise("revision", session_ref="other", command_id="foreign", action="commit",
                           preview_id=first["receipt"]["preview_id"])
        except ValueError as exc:
            assert str(exc) == "revision_session_mismatch"
        else:
            raise AssertionError("foreign preview accepted")
        with patch.object(mastery_revision, "_invoke", lose_receipt):
            committed = adapter.revise("revision", session_ref="one", command_id="commit",
                action="commit", preview_id=first["receipt"]["preview_id"])
        assert committed["status"] == "unknown"
        reopened = MasteryAdapter(Path(folder), guard=synthetic_guard("authoring"))
        committed = reopened.recover_revision("revision", session_ref="one", command_id="commit")
        assert committed["status"] == "confirmed" and committed["receipt"]["current_matches"]
        assert writes == ["preview", "commit"]
        try:
            reopened.revise("revision", session_ref="one", command_id="stale", action="commit",
                            preview_id=second["receipt"]["preview_id"])
        except ValueError as exc:
            assert str(exc) == "stale_preview"
        else:
            raise AssertionError("stale preview accepted")
        print(json.dumps({"writes_with_lost_receipts": writes,
            "base_revision": state["path_revision"],
            "applied_revision": committed["receipt"]["applied_revision"],
            "current_matches": committed["receipt"]["current_matches"],
            "point_replacements": first["receipt"]["point_replacements"]}, indent=2))


if __name__ == "__main__":
    main()
