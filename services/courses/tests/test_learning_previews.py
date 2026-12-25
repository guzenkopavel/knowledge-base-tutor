import os
from contextlib import contextmanager

import pytest

from scripts.learning_lab import programs
from scripts.learning_lab.bootstrap import bootstrap
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import previews, progress, session
from services.courses.storage import connect, uid


class Reviewed:
    def review(self, m):
        return self.reviewed(m)


@contextmanager
def gateway(actor):
    yield Reviewed()


@pytest.mark.skipif(os.getenv("LEARNING_LAB_TEST") != "1", reason="Docker lab")
def test_previews(monkeypatch):
    env = os.environ.copy()
    try:
        bootstrap("progress-tests")
        monkeypatch.setattr(previews, "gateway", gateway)
        actors = programs.seed()["actors"]
        with connect() as db:
            tenant = actors["learner"]["tenant_id"]
            student = authorize(db, "a", tenant, actors["learner"]["subject_id"], 1)
            other = authorize(db, "a", tenant, actors["peer"]["subject_id"], 1)
            author = authorize(db, "a", tenant, "author", 1)
        data = programs.authoring_inputs()["import"]
        blocked = previews.prepare(student, data, programs)
        assert not blocked.ready
        data["origin"]["useApprovedAssessment"] = True
        ready = previews.prepare(student, data, programs)
        assert ready.ready
        with connect() as db:
            key = previews.save(db, student, ready, data)["resourceId"]
            assert previews.report(db, student, key)["publishable"]
            with pytest.raises(Failure):
                previews.report(db, other, key)
            with pytest.raises(Failure):
                session.enrollment(
                    db,
                    other,
                    key,
                    actors["teacher"]["subject_id"],
                    ["motion.v1", "graph"],
                )
            en = session.enrollment(
                db,
                student,
                key,
                actors["teacher"]["subject_id"],
                ["motion.v1", "graph"],
            )
            assert any(
                c["enrollmentId"] == en["id"]
                for c in progress.report(db, student)["courses"]
            )
        request = programs.authoring_inputs()["request"]
        request["origin"]["goal"] += " " + uid()
        draft = previews.prepare(author, request, programs)
        assert draft.ready
        with connect() as db:
            saved = previews.save(db, author, draft, request)
        post = {"draftId": saved["resourceId"], "digest": draft.fingerprint}
        op = uid()
        receipt = previews.publish(author, post, saved["version"], op, programs)
        assert previews.publish(author, post, saved["version"], op, programs) == receipt
        with pytest.raises(Failure):
            previews.publish(other, post, saved["version"], op, programs)
        template = {
            "course": "mobile-appsec",
            "origin": {"kind": "template", "editionId": receipt["resourceId"]},
        }
        assert previews.prepare(student, template, programs).ready
    finally:
        os.environ.clear()
        os.environ.update(env)
