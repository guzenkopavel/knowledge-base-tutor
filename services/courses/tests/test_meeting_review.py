"""Independent Library and PostgreSQL review of a closed DeepTutor meeting."""

# ruff: noqa: F811
import os

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.fixtures.oracles import CASE_ANSWERS, motion_reference
from scripts.learning_lab.web import application
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import (
    lesson_meeting,
    mastery,
    meeting_review,
    progress,
    publication,
    session,
    work,
)
from services.courses.learning.library import Library
from services.courses.learning.tool_sources import ASSESSMENT_FAMILIES
from services.courses.storage import connect, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_mastery_binding import post


def test_closed_meeting_reviews_all_pinned_criteria(library_lab, monkeypatch):
    manifests = [programs.mastery_programs()[k] for k in ("physics-9", "mobile-appsec")]
    with library.client(os.environ, "editor") as editor:
        library.install(editor, manifests, programs.materials())
    for manifest in manifests:
        with library.client(os.environ, "courses", "learner") as reader:
            prepared = publication.prepare(manifest, Library(reader, programs.supports),
                families=programs.families(), capabilities=manifest["requiredCapabilities"])
        assert prepared.ready, prepared.gaps
        with connect() as db:
            who = lab_actors()
            author = authorize(db, who["author"]["app_id"], who["author"]["tenant_id"], "author", 1)
            edition = publication.publish(db, author, prepared, expected=0, fingerprint=prepared.fingerprint)
            learner = authorize(db, who["learner"]["app_id"], who["learner"]["tenant_id"],
                                who["learner"]["subject_id"], 1)
            monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", edition)
            e = session.enrollment(db, learner, edition, who["teacher"]["subject_id"],
                                   [*manifest["requiredCapabilities"], "mastery.v1"])
            sid = "probe" if manifest["profile"]["id"] == "physics-9" else "proposal"
            step = manifest["steps"][sid]
            placement = next(p for p in step["placements"] if manifest["placements"][p]["purpose"] == "assess")
            variant = step["variant"]["id"]
            criteria = {k: manifest["criteria"][k]["criterion"]["revision"] for k in step["criteria"]}
            attempt = work.begin(db, e, step=sid, variant=variant, revision=1,
                family=ASSESSMENT_FAMILIES[variant], mode="assessment",
                subject=step["type"], evaluation_ref=placement, criteria=criteria,
                context={"binding": e["state"]["mastery"], "goal": manifest["placements"][placement]["goal"],
                         "reviewStep": sid, "eligibleCriteria": sorted(criteria),
                         "method": step["method"], "view": step["view"], "recommended": step["placements"]})
            if step["type"] == "motion.v1":
                ref = motion_reference(programs.variants()[variant]["points"])
                answers = {"stop": "; ".join(f"{a} до {b} с" for a, b in ref["stops"]),
                    "distance": f"{ref['distance']} м",
                    "displacement": f"{ref['displacement']} м",
                    "velocity": "; ".join(str(v) for v in ref["velocities"]) + " м/с",
                    "mean-speed": f"{ref['mean_speed']} м/с", "justification": "непонятная запись"}
            else:
                ref = CASE_ANSWERS[variant]
                answers = {"retention": ref["retention"], "visibility": ref["visibility"],
                           "authorship": ref["authorship"][0], "justification": ref["authorship"][0]}
            parts = {"criterion:" + k: v for k, v in answers.items()}
            _, revision = work.save(db, work.active(db, e, attempt), {
                "baseRevision": 0, "parts": parts, "attachments": [], "input": "text",
                "confirmed": True, "acceptedEditIds": []})
            operation, submission = uid(), uid()
            mastery._store_receipt(db, learner, uid(), uid(), operation, e["version"], "confirmed", e["id"])
            conditions = {"meetingId": e["state"]["meeting"], "generation": e["generation"],
                "editionId": edition, "accountRevision": learner.revision,
                "binding": e["state"]["mastery"], "goal": manifest["placements"][placement]["goal"],
                "criterionParts": {k: "criterion:" + k for k in criteria},
                "teacher": who["teacher"]["subject_id"]}
            db.execute("INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions) VALUES(%s,%s,%s,%s,%s)",
                       (submission, attempt, revision, operation, Jsonb(conditions)))
            closed = lesson_meeting.close(db, learner, e["id"], e["version"], uid(),
                {"generation": e["generation"], "meetingId": e["state"]["meeting"]})
            assert closed["state"] == "confirmed"
        if step["type"] == "motion.v1":
            # An unavailable authorization must not publish anything. Retry
            # explicitly against the same immutable job after access returns.
            with monkeypatch.context() as blocked:
                def denied(*_args):
                    raise Failure()

                blocked.setattr(meeting_review, "_evaluate", denied)
                assert meeting_review.tick()
            with connect() as db:
                failed = meeting_review.view(db, learner, e["id"], e["state"]["meeting"])
                assert failed["submissions"][0]["canRetry"]
                original = meeting_review.row(db, """SELECT * FROM learning_review_jobs
                    WHERE submission=%s""", (submission,))
                assert original["result"] == {"reasonCode": "review_required"}
            app = application()
            app.state.learning = programs
            client = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
            client.headers["origin"] = os.environ["COURSES_ORIGIN"]
            login = client.post("/lab/login/learner")
            client.headers["x-csrf-token"] = login.json()["csrf"]
            path = f"/enrollments/{e['id']}/meetings/{e['state']['meeting']}/review/retry"
            key = uid()
            body = {"submissionId": submission}
            with connect() as db:
                db.execute("UPDATE learning_enrollments SET frozen=true WHERE id=%s", (e["id"],))
            assert post(client, path, body, failed["revision"]).status_code == 409
            with connect() as db:
                db.execute("UPDATE learning_enrollments SET frozen=false WHERE id=%s", (e["id"],))
            receipt = post(client, path, body, failed["revision"], key)
            assert receipt.status_code == 200, receipt.text
            assert receipt.json()["state"] == "confirmed"
            assert post(client, path, body, failed["revision"], key).json() == receipt.json()
            assert post(client, path, {"submissionId": uid()}, failed["revision"], key).status_code == 409
            peer = TestClient(app, base_url=os.environ["COURSES_ORIGIN"])
            peer.headers["origin"] = os.environ["COURSES_ORIGIN"]
            peer_login = peer.post("/lab/login/peer")
            peer.headers["x-csrf-token"] = peer_login.json()["csrf"]
            assert post(peer, path, body, failed["revision"]).status_code in {403, 404}
            with connect() as db:
                queued = meeting_review.row(db, "SELECT * FROM learning_review_jobs WHERE id=%s",
                                            (original["id"],))
                assert queued["input_digest"] == original["input_digest"]
                assert queued["input"] == original["input"]
            with monkeypatch.context() as blocked:
                blocked.setattr(meeting_review, "_evaluate", denied)
                assert meeting_review.tick()
            # Replaying the first receipt cannot enqueue a second evaluation.
            assert post(client, path, body, failed["revision"], key).json() == receipt.json()
            with connect() as db:
                again = meeting_review.view(db, learner, e["id"], e["state"]["meeting"])
                assert again["submissions"][0]["canRetry"]
            assert post(client, path, body, failed["revision"]).status_code == 200
        assert meeting_review.tick()
        with connect() as db:
            view = meeting_review.view(db, learner, e["id"], e["state"]["meeting"])
            decisions = {c["criterionId"]: c for c in view["submissions"][0]["criteria"]}
            assert set(decisions) == set(criteria)
            assert not view["submissions"][0]["canRetry"]
            assert decisions["distance" if step["type"] == "motion.v1" else "retention"]["status"] == "confirmed"
            if step["type"] == "motion.v1":
                assert decisions["justification"]["status"] == "uncertain"
                assert len(decisions) == 6
            assert db.execute("SELECT stage FROM learning_enrollments WHERE id=%s", (e["id"],)).fetchone()[0] == "paused"
            course = next(c for c in progress.report(db, learner)["courses"] if c["enrollmentId"] == e["id"])
            skills = {s["criterionId"]: s for g in course["goals"] for s in g["criteria"]}
            confirmed = "distance" if step["type"] == "motion.v1" else "retention"
            assert skills[confirmed]["confirmed"], skills[confirmed]["history"]
            if step["type"] == "motion.v1":
                assert not skills["justification"]["confirmed"]
                assert any(p["status"] == "uncertain" for p in skills["justification"]["history"])
            assert meeting_review.guidance(db, learner, e["id"])["openCriteria"] or step["type"] == "appsec.v1"
        assert not meeting_review.tick()
