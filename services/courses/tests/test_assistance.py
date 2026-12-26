"""Delivery ranges preserve criterion-level evidence."""
import pytest

from scripts.learning_lab import programs
from services.courses.contracts import Failure
from services.courses.learning import assistance


def test_partial_and_unclassified_delivery(monkeypatch):
    confirmed, uncertain = [], []
    monkeypatch.setattr(assistance, "possible", lambda *_: {"privacy", "owner"})
    monkeypatch.setattr(assistance, "spans", lambda *_, **__: None)
    monkeypatch.setattr(assistance.work, "assist", lambda _db, _a, keys, _s: confirmed.extend(sorted(keys)))
    monkeypatch.setattr(assistance.work, "uncertain_assist", lambda _db, _a, keys: uncertain.extend(sorted(keys)))
    text = "Сначала смотрим превью, затем владельца."
    spans = {"privacy": (16, 22), "owner": None}
    args = (None, None, "enrollment", {"context": {}}, "fragment")
    assistance.record(*args, 0, 5, text=text, criteria=spans)
    assert not confirmed and uncertain == ["owner"]
    uncertain.clear()
    assistance.record(*args, 0, 22, text=text, criteria=spans)
    assert confirmed == ["privacy"] and uncertain == ["owner"]
    confirmed.clear()
    uncertain.clear()
    assistance.record(*args, 0, 1, text=text)
    assert not confirmed and uncertain == ["owner", "privacy"]
    uncertain.clear()
    assistance.record(*args, 0, 0, text=text)
    assert not confirmed and not uncertain


def test_composite_review_includes_sibling_criteria(monkeypatch):
    manifest = programs.mastery_programs()["physics-9"]
    step = manifest["steps"]["probe"]
    criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
    attempt = {"context": {"editionId": "edition", "goal": "vector",
                           "reviewStep": "probe", "eligibleCriteria": sorted(criteria)},
               "evaluation_ref": "probe-prompt", "criteria": criteria}
    monkeypatch.setattr(assistance.publication, "edition", lambda *_: {"manifest": manifest})
    assert assistance.possible(None, None, "enrollment", attempt) == set(criteria)
    assert "mean-speed" not in manifest["goals"]["vector"]["criteria"]
    shown = []
    monkeypatch.setattr(assistance.work, "assist", lambda _db, _a, keys, _s: shown.extend(keys))
    assistance.record(None, None, "enrollment", attempt, "fragment", 0, 7,
                      text="Скорость", criteria={"mean-speed": (0, 7)})
    assert shown == ["mean-speed"]
    attempt["context"]["eligibleCriteria"] = ["velocity"]
    with pytest.raises(Failure):
        assistance.possible(None, None, "enrollment", attempt)
