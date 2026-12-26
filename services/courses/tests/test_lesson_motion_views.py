"""Check synthetic motion projections and reject invalid source time axes."""

import pytest

from scripts.learning_lab.dt4_programs import sources
from services.courses.contracts import Failure
from services.courses.learning import lesson_space, motion, tool_catalog
from services.courses.storage import digest


def test_g6_interval_and_g9_distinct_axes(monkeypatch):
    data = sources()

    def project(name, view, selection):
        source = data[name]
        resource = {"id": name, "version": "1", "kind": "graph",
                    "points": [{"time": t, "position": x}
                               for t, x in zip(source["t"], source["x"], strict=True)]}
        monkeypatch.setattr(lesson_space, "_load", lambda *_: ({"revision": 1}, resource))
        monkeypatch.setattr(lesson_space, "_public", lambda *_: {
            "selection": selection, "view": view, "workRevision": 0})
        return lesson_space.context(None, None, "enrollment", name, 1, resolve=None)["points"]

    assert project("G6", "coordinate", {"kind": "interval", "start": 1, "end": 4}) == [
        {"time": 1, "position": 5}, {"time": 4, "position": 5}]
    assert motion.model(data["G6"])["distance"] == 7
    assert project("G9", "coordinate", {"kind": "time", "time": 5}) == [{"time": 5, "position": 1}]
    assert project("G9", "distance", {"kind": "time", "time": 5}) == [{"time": 5, "position": 9}]
    bad = {**data["G6"], "t": [0, 1, 1, 6]}
    with pytest.raises(Failure):
        tool_catalog.validate_source({"id": "G6", "revision": 1, "digest": digest(bad)}, bad)
