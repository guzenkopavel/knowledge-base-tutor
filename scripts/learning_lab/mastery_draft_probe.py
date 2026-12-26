"""Run one local native draft, then reopen its receipt without inference.

PYTHONPATH=. .venv/bin/python -B scripts/learning_lab/mastery_draft_probe.py
"""
import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts.learning_lab.mastery_probe import synthetic_guard
from services.courses.engine.deeptutor.guard import SourceFragment
from services.courses.engine.deeptutor.mastery import MasteryAdapter


def main():
    texts = (
        "Средняя путевая скорость равна отношению пройденного пути ко времени.",
        "На графике пути от времени наклон участка показывает скорость движения.",
    )
    sources = tuple(SourceFragment("lab", "physics", "v1", str(i), "author", text,
                                   hashlib.sha256(text.encode()).hexdigest())
                    for i, text in enumerate(texts))
    base = synthetic_guard("authoring")
    usage, reserved = [], []
    def reserve(binding, request, amount):
        accepted = base.reserve(binding, request, amount)
        if accepted:
            reserved.append(amount)
        return accepted
    def settle(binding, request, value):
        usage.append(value)
        base.settle(binding, request, value)
    guard = replace(base, sources=sources, selected=tuple(s.key for s in sources),
                    reserve=reserve, settle=settle)
    with TemporaryDirectory(prefix="persea-draft-probe-") as home:
        adapter = MasteryAdapter(Path(home), guard=guard)
        result = adapter.draft("f6", command_id="draft", name="Физика 6 класс",
                               goal="Вычислять среднюю путевую скорость и читать график пути.",
                               teaching_language="ru")
        reopened = MasteryAdapter(Path(home), guard=guard).read_draft("f6", "draft")
        repeated = adapter.draft("f6", command_id="draft", name="Физика 6 класс",
                                 goal="Вычислять среднюю путевую скорость и читать график пути.",
                                 teaching_language="ru")
        assert result == reopened == repeated
        assert result["status"] == "ready" and result["audit"]["exact"] is True, result
        modules = result["draft"]["modules"]
        expected = {s.key for s in sources}
        assert modules and all(m.get("source_refs") and set(m["source_refs"]) <= expected for m in modules)
        assert {key for m in modules for key in m["source_refs"]} == expected
        def has_russian(value):
            return isinstance(value, str) and re.search(r"[А-Яа-яЁё]", value) is not None
        assert all(has_russian(m.get("name")) and has_russian(m.get("objective"))
                   and m.get("knowledge_points")
                   and all(has_russian(p.get("name")) for p in m["knowledge_points"])
                   for m in modules), modules
        assert len(reserved) == len(usage) == 1 and usage[0] is not None
        assert 0 < usage[0]["total_tokens"] <= reserved[0]
        print(json.dumps({"status": result["status"], "audit": result.get("audit"),
                          "modules": [{"name": m["name"], "objective": m.get("objective"),
                                       "knowledge_points": m["knowledge_points"],
                                       "source_refs": m.get("source_refs", [])}
                                      for m in (result.get("draft") or {}).get("modules", [])],
                          "reserved": reserved, "usage": usage, "reopened": True},
                         ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
