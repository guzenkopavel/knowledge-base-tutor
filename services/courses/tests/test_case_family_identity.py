from copy import deepcopy

import pytest

from services.courses.contracts import Failure
from services.courses.learning import tool_catalog as catalog
from services.courses.learning import tool_sources as sources
from services.courses.storage import digest


def ref(name, source):
    return {"id": "learning-demo:" + name, "revision": 1, "digest": digest(source)}


def test_reviewed_case_alias_keeps_family_identity(monkeypatch):
    original = sources.ASSESSMENT_REVIEWED["report"][1]
    renamed = deepcopy(original)
    for event in renamed["events"]:
        event["label"] = event["label"].replace("Ольг", "Анн").replace("Максим", "Борис")
    monkeypatch.setitem(sources.ASSESSMENT_REVIEWED, "renamed-report", ("reviewed", renamed))
    monkeypatch.setitem(sources.ASSESSMENT_FAMILIES, "renamed-report", "report")
    assert catalog._case_source(original)[1] != catalog._case_source(renamed)[1]
    assert catalog.validate_source(ref("report", original), original)[1] == catalog.validate_source(
        ref("renamed-report", renamed), renamed)[1] == sources.family_semantic("report")
    assert sources.family_semantic("A-17") != sources.family_semantic("report")


def test_registered_case_cannot_change_under_pinned_identity():
    original = sources.ASSESSMENT_REVIEWED["A-17"][1]
    changed = deepcopy(original)
    changed["events"][0]["label"] = "Другое условие"
    with pytest.raises(Failure):
        catalog.validate_source(ref("A-17", changed), changed)
