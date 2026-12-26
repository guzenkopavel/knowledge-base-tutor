"""Cross-service pilot checks using the Library HTTP boundary and Courses storage."""

import os
from contextlib import nullcontext
from dataclasses import replace

from scripts.learning_lab.bootstrap import bootstrap
from scripts.learning_lab.fixtures import seed
from services.courses.http.auth import authorize
from services.courses.learning import effectiveness
from services.courses.learning.library import Library
from services.courses.learning.methods import MethodConflict
from services.courses.storage import connect
from services.courses.tests.test_learning_effectiveness import PLAN, cohort
from services.courses.tests.test_methods import compile_plan, fade
from services.knowledge_library.tests.test_graph import decide, propose, put
from services.knowledge_library.tests.test_graph import lab as lab  # noqa: PLC0414
from services.knowledge_library.tests.test_isolation import resource, write


def test_effectiveness_with_live_library_access(lab, server, clients, monkeypatch):
    p, cid, _source, knowledge = lab
    k = knowledge("pilot-effect")
    decide(p, k)
    ref = put(p, {**resource(cid), "objectId": "pilot-practice"})
    decide(p, ref, linkId=propose(p, ref, k, "explain"))
    placement = {
        "resource": ref,
        "knowledge": k,
        "format": "text",
        "role": "explain",
        "purpose": "display",
        "language": "ru",
        "assists": [],
    }
    before = os.environ.copy()
    try:
        for key, value in server[1].items():
            monkeypatch.setenv(key, value)
        bootstrap("library-tests")
        with connect() as db, db.transaction(force_rollback=True):
            actors = seed()["actors"]
            student = actors["learner"]
            author = authorize(db, student["app_id"], student["tenant_id"], "author", 1)
            teacher = authorize(db, *author.scope, actors["teacher"]["subject_id"], 1)
            cohort(db, author.scope, teacher.subject, placement=placement)
            monkeypatch.setattr(effectiveness, "connect", lambda: nullcontext(db))
            library = Library(p, None)

            # All placements used by this cohort refer to the single reviewed resource.
            def report():
                return effectiveness.summary(
                    author, PLAN, access=lambda _owner: nullcontext(library)
                )

            result = report()
            assert result["outcomes"]["assessment"] == {
                "state": "observed",
                "eligible": 20,
                "checked": 16,
                "succeeded": 12,
                "unknown": 4,
            }
            assert result["outcomes"]["review"] == {
                "state": "observed",
                "eligible": 12,
                "checked": 8,
                "succeeded": 6,
                "unknown": 4,
            }
            assert not result["causal"] and not result["ranking"]
            write(
                p,
                "setGrant",
                {
                    "collectionId": cid,
                    "recipient": {"application": clients["Pid"], "tenant": "school"},
                    "ref": ref,
                    "rights": ["discover"],
                    "expectedPolicyRevision": 1,
                },
            )
            assert report()["outcomes"]["state"] == "unmeasured"
    finally:
        os.environ.clear()
        os.environ.update(before)


def test_methods_with_live_library_access(lab, clients):
    p, cid, _source, knowledge = lab
    k = knowledge("pilot-method")
    decide(p, k)
    ref = put(p, {**resource(cid), "objectId": "pilot-method-resource"})
    decide(
        p,
        ref,
        linkId=propose(p, ref, k, "practice", observedAction="Проверить результат"),
    )
    placement = {
        "resource": ref,
        "knowledge": k,
        "format": "text",
        "role": "practice",
        "purpose": "display",
        "language": "ru",
        "assists": [],
    }
    library = Library(p, None)
    physics, appsec = fade("physics"), fade("appsec")
    for manifest, supports in (physics, appsec):
        manifest["placements"]["scene"].update(
            {k: v for k, v in placement.items() if k != "assists"}
        )
        assert library.inspect({"scene": manifest["placements"]["scene"]}) == {
            "scene": True
        }
        compile_plan(manifest, supports)
    write(
        p,
        "setGrant",
        {
            "collectionId": cid,
            "recipient": {"application": clients["Pid"], "tenant": "school"},
            "ref": ref,
            "rights": [],
            "expectedPolicyRevision": 1,
        },
    )

    import pytest

    for manifest, supports in (physics, appsec):
        available = library.inspect({"scene": manifest["placements"]["scene"]})["scene"]
        assert not available
        revoked = {**supports, "scene": replace(supports["scene"], available=available)}
        with pytest.raises(MethodConflict, match="missing_resource"):
            compile_plan(manifest, revoked)
