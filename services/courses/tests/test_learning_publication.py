import json
import os
from copy import deepcopy

import pytest

from services.courses.contracts import CONTRACTS, Failure
from services.courses.learning import publication
from services.courses.learning.curriculum import bindings
from services.courses.learning.methods import Support


class Reviewed:
    def __init__(self, missing=()):
        self.missing = missing

    def review(self, m):
        return {
            k: Support(frozenset([v["role"]]), assists=frozenset(v["assists"]))
            for k, v in m["placements"].items()
            if k not in self.missing
        }


def manifest():
    m = json.loads((CONTRACTS / "examples/manifest.v2.physics.json").read_text())
    m.update(bindings("physics-intro", 2))
    for step in m["steps"].values():
        step["criteria"] = ["stop", "distance"]
    return m


def compile_course(m, port=None, **options):
    return publication.prepare(
        m,
        port or Reviewed(),
        families={"F1-ruler": "F1", "F2-ruler": "F2"},
        capabilities=options.pop("capabilities", {"motion.v1", "ruler"}),
        **options,
    )


def test_required():
    m = manifest()
    plan = compile_course(m, Reviewed(["reading"]))
    assert plan.ready and plan.optional == ("reading",) and plan.minutes == 10
    assert not compile_course(m, Reviewed(["trial"])).ready
    assert not compile_course(m, seen={"F2"}).ready
    assert not compile_course(m, capabilities={"motion.v1"}).ready
    m["goals"]["observe"]["prerequisites"] = ["measure"]
    m["goals"]["measure"]["prerequisites"] = ["observe"]
    assert "Цикл" in compile_course(m).gaps[0]
    m["steps"]["watch"]["type"] = "unknown"
    with pytest.raises(Failure):
        compile_course(m)


@pytest.mark.skipif(os.getenv("LEARNING_LAB_TEST") != "1", reason="Docker lab")
def test_publish(monkeypatch):
    from scripts.learning_lab.bootstrap import bootstrap
    from services.courses.http.auth import authorize
    from services.courses.storage import connect, uid

    before = os.environ.copy()
    try:
        bootstrap("work-tests")
        m = manifest()
        m["course"] = uid()
        first = compile_course(m)
        with connect() as db:
            editor = authorize(db, "a", "demo", "author", 1)
            student = authorize(db, "a", "demo", "student", 1)
            publication.save_preview(db, editor, first, 0)
            eid = publication.publish(
                db, editor, first, expected=0, fingerprint=first.fingerprint
            )
            assert (
                publication.publish(
                    db, editor, first, expected=0, fingerprint=first.fingerprint
                )
                == eid
            )
        second = deepcopy(m)
        second["edition"] = "v2"
        second["steps"]["watch"]["minutes"] = 8
        rejected = compile_course(second, Reviewed(["trial"]))
        with pytest.raises(Failure), connect() as db:
            publication.publish(
                db, editor, rejected, expected=1, fingerprint=rejected.fingerprint
            )
        with connect() as db:
            assert db.execute(
                "SELECT version FROM learning_courses WHERE course=%s", (m["course"],)
            ).fetchone() == (1,)
            approved = compile_course(second)
            newer = publication.publish(
                db, editor, approved, expected=1, fingerprint=approved.fingerprint
            )
            assert newer != eid
            assert publication.edition(db, student, eid)["manifest"] == m
            assert db.execute(
                "SELECT count(*) FROM learning_placements WHERE edition_id=%s", (eid,)
            ).fetchone() == (6,)
            assert publication.edition(db, student, newer)["manifest"] == second
    finally:
        os.environ.clear()
        os.environ.update(before)


def test_three_programs():
    from scripts.learning_lab.programs import families, programs, supports
    from services.courses.learning.catalog.profiles import Ref
    from services.courses.learning.contracts import DraftReport
    from services.courses.learning.library import request_missing

    class Preparation:
        def review(self, manifest):
            return supports(manifest)

        def request(self, placement, *, key):
            return {"id": key, "state": "deferred"}

    port = Preparation()
    assert request_missing(port, {"version": 1}) == request_missing(
        port, {"version": 1}
    )
    for course, m in programs().items():
        options = {"families": families(), "capabilities": m["requiredCapabilities"]}
        prepared = publication.prepare(m, port, **options)
        assert prepared.ready, course
        assert DraftReport.model_validate(prepared.report(0)).publishable
        revoked = Ref(**m["steps"][m["entry"]]["method"])
        assert not publication.prepare(
            m, port, revoked=frozenset([revoked]), **options
        ).ready
        changed = deepcopy(m)
        changed["origin"] = {
            "kind": "import",
            "source": {"id": "vendor", "revision": 3},
        }
        changed["edition"] = "second"
        assert (
            publication.prepare(changed, port, **options).fingerprint
            != prepared.fingerprint
        )
