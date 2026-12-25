"""Real PostgreSQL, native evaluation, two independently signed synthetic principals."""

import pytest
from scripts.learning_lab.fixtures import seed
from services.courses.contracts import Failure
from services.courses.storage import connect, digest, uid
from services.courses.http.auth import authorize
from services.courses.learning import session, executor, reviews, progress
from .test_learning_session import lab, answer, start


@pytest.mark.usefixtures("lab")
def test_owner_only_confirmation():
    port, owner, eid = start("mobile-appsec")
    answer(
        owner,
        eid,
        {
            "retention": "Ирина снова открывает сохранённый документ.",
            "private": "отдельный фрагмент",
        },
    )
    assert executor.tick(access=port.gateway)
    with connect() as db:
        principals = seed()["actors"]

        def as_actor(name):
            return authorize(db, *owner.scope, principals[name]["subject_id"], 1)

        reviewer = as_actor("teacher")
        other = as_actor("alternate")
        peer = as_actor("peer")

        def read(actor):
            return reviews.records(db, actor)["items"]

        item = read(owner)[0]
        sid = item["submissionId"]
        data = dict(submissionId=sid, decisionRevision=1)
        version = item["version"]

        def run(actor, action, payload, key=None):
            return session.receipt(
                db,
                actor,
                key or uid(),
                digest([version, action, payload]),
                lambda: reviews.apply(db, actor, eid, version, action, payload),
            )

        version = run(owner, "portfolio", data | {"include": True})["version"]
        assert read(owner)[0]["included"] and not read(peer)
        data.update(criterionId="retention")
        version = run(owner, "appeal", data | {"reason": "Уточните основание"})[
            "version"
        ]
        assert not read(other) and "отдельный фрагмент" not in str(read(reviewer))
        assert read(owner)[0]["decisions"][0]["status"] == "disputed"
        data.update(decisionRevision=2)
        proposal = data | {
            "resolution": "revoke",
            "reason": "Отсутствует подтверждение.",
        }
        with pytest.raises(Failure), db.transaction():
            run(other, "review", proposal)
        with pytest.raises(Failure), db.transaction():
            run(owner, "confirmReview", data)
        version = run(reviewer, "review", proposal)["version"]
        assert read(owner)[0]["decisions"][0]["status"] == "disputed"
        with pytest.raises(Failure), db.transaction():
            run(owner, "confirmReview", data | {"decisionRevision": 1})
        key = uid()
        receipt = run(owner, "confirmReview", data, key)
        assert receipt == run(owner, "confirmReview", data, key)
        final = read(owner)[0]
        assert final["included"] and final["workRevision"] == item["workRevision"]
        assert final["decisions"][0]["status"] == "revoked"
        assert not read(reviewer)
        assert len(progress._read(db, owner)[eid].rows) == 3
