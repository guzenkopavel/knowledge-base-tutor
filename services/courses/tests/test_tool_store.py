"""Pinned catalog work, independent assessment, publication and live Library revocation."""

# ruff: noqa: F811
import os
from dataclasses import replace

import pytest

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors
from scripts.learning_lab.publish_lesson_tool import issue
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import session, tool_release
from services.courses.learning import tool_store as store
from services.courses.learning.tool_sources import LibrarySources, reference
from services.courses.storage import connect, digest, uid
from services.courses.tests.test_mastery_authoring import library_lab  # noqa: F401
from services.courses.tests.test_tool_catalog import context, examples


def test_mcp_exposure_blocks_legacy_transfer_in_another_course(
    library_lab, monkeypatch
):
    import os

    from services.courses.learning import publication, work
    from services.courses.learning.lesson_presentations import _spec
    from services.courses.learning.library import Library
    from services.courses.learning.tool_sources import (
        AssessmentSources,
        assessment_reference,
    )

    monkeypatch.delenv("COURSES_DEEPTUTOR_EDITIONS", raising=False)
    manifest = programs.mastery_programs()["physics-9"]
    ids = {
        p[k]["objectId"]
        for p in manifest["placements"].values()
        for k in ("resource", "knowledge")
    }
    with library.client(os.environ, "editor") as editor:
        library.install(
            editor,
            [manifest],
            [d for d in programs.materials() if d["objectId"] in ids],
        )
    with library.client(os.environ, "courses", "learner") as reader:
        prepared = publication.prepare(
            manifest,
            Library(reader, programs.supports),
            families=programs.families(),
            capabilities=manifest["requiredCapabilities"],
        )
    assert prepared.ready, prepared.gaps
    actors = lab_actors()
    learner, teacher = actors["learner"], actors["teacher"]["subject_id"]
    with connect() as db:
        actor = authorize(
            db, learner["app_id"], learner["tenant_id"], learner["subject_id"], 1
        )
        editor = authorize(db, *actor.scope, "author", 1)
        other_edition = publication.publish(
            db, editor, prepared, expected=0, fingerprint=prepared.fingerprint
        )
        first = session.enrollment(
            db,
            actor,
            library_lab,
            teacher,
            programs.mastery_programs()["physics-intro"]["requiredCapabilities"],
        )
        second = session.enrollment(
            db, actor, other_edition, teacher, manifest["requiredCapabilities"]
        )
        intro = publication.edition(db, actor, library_lab)["manifest"]
        placement_id, placement = next(
            (k, p)
            for k, p in intro["placements"].items()
            if p["resource"]["objectId"] == "F2-ruler"
        )
        ref = assessment_reference(placement)
        ctx = context(
            owner=actor.owner,
            enrollment=first["id"],
            generation=first["generation"],
            edition=library_lab,
            mode="assessment",
            approved_template="physics.ruler@1",
            evaluation_ref=placement_id,
        )
        resolver = AssessmentSources(
            actor,
            {**placement, "id": placement_id},
            ctx.criterion,
            ref,
            ctx.approved_template,
        )
        instance = store.create(
            db,
            ctx,
            ref,
            _spec("physics.ruler@1", ref, "assessment"),
            "first-F2",
            resolve=resolver,
            authorize=lambda *_: True,
        )
        store.observe(
            db,
            ctx,
            instance["id"],
            "shown",
            {"kind": "shown", "tools": ["cart"]},
            resolve=resolver,
            authorize=lambda *_: True,
        )
        ed = publication.edition(db, actor, other_edition)
        db.execute(
            "UPDATE learning_attempts SET closed=true WHERE id=%s",
            (second["state"]["attempt"],),
        )
        session.enter(db, actor, second, ed, "transfer", "Проверка переноса")
        attempt = work.active(db, second, second["state"]["attempt"])
        assert attempt["family"] == "F2"
        with pytest.raises(Failure) as rejected:
            session.show(db, actor, second, ed, attempt, second["state"]["prompt"])
        assert rejected.value.body["code"] == "fresh_task_required"


def test_pinned_catalog_with_live_library(library_lab, monkeypatch):
    actors = lab_actors()
    manifest = programs.mastery_programs()["physics-intro"]
    placements = tuple(manifest["placements"].values())
    ref = reference(
        next(
            p["resource"] for p in placements if p["resource"]["objectId"] == "F1-ruler"
        )
    )
    _, _, original = list(examples())[1]
    spec = {**original, "source": ref["id"]}
    teacher = actors["teacher"]["subject_id"]

    def actor(db, name):
        a = actors[name]
        return authorize(db, a["app_id"], a["tenant_id"], a["subject_id"], 1)

    def enroll(db, a):
        return session.enrollment(
            db, a, library_lab, teacher, manifest["requiredCapabilities"]
        )

    with connect() as db:
        learner, peer = actor(db, "learner"), actor(db, "peer")
        first, second = enroll(db, learner), enroll(db, peer)
        ctx = context(
            owner=learner.owner,
            enrollment=first["id"],
            generation=first["generation"],
            edition=library_lab,
        )
        other = replace(
            ctx,
            owner=peer.owner,
            enrollment=second["id"],
            generation=second["generation"],
        )
        permit = lambda c, _op: c.owner in {learner.owner, peer.owner}
        resolver = LibrarySources(learner, placements)
        peer_resolver = LibrarySources(peer, placements)
        opened = store.create(
            db, ctx, ref, spec, "create-1", resolve=resolver, authorize=permit
        )
        assert (
            store.create(
                db, ctx, ref, spec, "create-1", resolve=resolver, authorize=permit
            )
            == opened
        )
        with pytest.raises(Failure):
            store.create(
                db,
                ctx,
                ref,
                {**spec, "selection": {"time": 1}},
                "create-1",
                resolve=resolver,
                authorize=permit,
            )
        manual = replace(
            ctx, capabilities=(ctx.capabilities - {"motion.time"}) | {"manual-frames"}
        )
        reopened = store.read(
            db, manual, opened["id"], resolve=resolver, authorize=permit
        )
        assert reopened["version"] == opened["version"]
        assert "play" not in reopened["public"]["capabilities"]["clock"]
        with pytest.raises(Failure):
            store.read(db, other, opened["id"], resolve=peer_resolver, authorize=permit)
        shared = {k: v for k, v in spec.items() if k != "selection"}
        approved = lambda c, r, d: c.publisher and r == ref and d == digest(shared)
        release_request = {
            "sourceLibraryRef": next(
                p["resource"]
                for p in placements
                if p["resource"]["objectId"] == "F1-ruler"
            ),
            "composition": shared,
            "objectId": "lesson-ruler-test",
            "revision": 1,
        }
        approved_hash = tool_release.checksum(
            tool_release.encode(tool_release.payload(ref, shared))
        )
        with library.client(os.environ, "editor") as editor:
            with pytest.raises(Failure):
                issue(editor, release_request, "not-approved")
            released = issue(editor, release_request, approved_hash)
        with pytest.raises(Failure):
            store.publish(
                db,
                replace(ctx, private_source=True),
                "private",
                0,
                ref,
                shared,
                resolve=resolver,
                authorize=permit,
                approve=approved,
                library_release=released,
            )
        with pytest.raises(Failure):
            store.publish(
                db,
                ctx,
                "not-author",
                0,
                ref,
                shared,
                resolve=resolver,
                authorize=permit,
                approve=approved,
                library_release=released,
            )
        author = actor(db, "author")
        author_ctx = replace(ctx, owner=author.owner, publisher=True)
        author_resolver = LibrarySources(author, placements)
        author_permit = lambda c, op: (
            c.owner == author.owner
            if op == "publish"
            else permit(c, op) or c.owner == author.owner
        )
        with pytest.raises(Failure):
            store.publish(
                db,
                author_ctx,
                "not-approved",
                0,
                ref,
                shared,
                resolve=author_resolver,
                authorize=author_permit,
                approve=lambda *_: False,
                library_release=released,
            )
        store.publish(
            db,
            author_ctx,
            "shared",
            0,
            ref,
            shared,
            resolve=author_resolver,
            authorize=author_permit,
            approve=approved,
            library_release=released,
        )
        borrowed = store.use_publication(
            db, other, "shared", 1, "peer-1", resolve=peer_resolver, authorize=permit
        )
        assert borrowed["id"] != opened["id"]
        # A new release must leave an already admitted instance pinned to v1.
        shared_v2 = {**shared, "tools": list(reversed(shared["tools"]))}
        request_v2 = {**release_request, "composition": shared_v2, "revision": 2}
        hash_v2 = tool_release.checksum(
            tool_release.encode(tool_release.payload(ref, shared_v2))
        )
        with library.client(os.environ, "editor") as editor:
            released_v2 = issue(editor, request_v2, hash_v2)
        approved_v2 = lambda c, r, d: (
            c.publisher and r == ref and d == digest(shared_v2)
        )
        store.publish(
            db,
            author_ctx,
            "shared",
            1,
            ref,
            shared_v2,
            resolve=author_resolver,
            authorize=author_permit,
            approve=approved_v2,
            library_release=released_v2,
        )
        assert (
            store.use_publication(
                db,
                other,
                "shared",
                1,
                "peer-1",
                resolve=peer_resolver,
                authorize=permit,
            )
            == borrowed
        )
        assert (
            store.read(
                db, other, borrowed["id"], resolve=peer_resolver, authorize=permit
            )
            == borrowed
        )
        newer = store.use_publication(
            db, other, "shared", 2, "peer-2", resolve=peer_resolver, authorize=permit
        )
        assert newer["id"] != borrowed["id"] and newer["version"] != borrowed["version"]
        raw = {
            "kind": "motion.candidate",
            "id": "G6@1",
            "units": ["s", "m"],
            "t": [0, 1, 4, 6],
            "x": [1, 5, 5, 2],
        }
        variant = store.propose_variant(
            db, ctx, ref, "physics.ruler@1", raw, resolve=resolver, authorize=permit
        )
        with pytest.raises(Failure):
            store.propose_variant(
                db,
                ctx,
                variant,
                "physics.ruler@1",
                raw,
                resolve=resolver,
                authorize=permit,
            )
        assessment = replace(
            ctx,
            mode="assessment",
            approved_template=spec["id"],
            evaluation_ref="evaluation",
        )

        def evaluate(key):
            if key != "evaluation":
                raise Failure(403, "action_denied")
            return {
                "criterion": assessment.criterion,
                "source": variant,
                "rule": "motion.linear@1",
            }

        evaluated = LibrarySources(learner, placements, evaluate=evaluate)
        exam_spec = {**shared, "source": variant["id"], "mode": "assessment"}
        exam = store.create(
            db,
            assessment,
            variant,
            exam_spec,
            "exam-1",
            resolve=evaluated,
            authorize=permit,
        )
        assert store.independent(
            db, assessment, exam["id"], resolve=evaluated, authorize=permit
        )
        with pytest.raises(Failure) as conflict:
            store.create(
                db,
                assessment,
                variant,
                exam_spec,
                "exam-other-key",
                resolve=evaluated,
                authorize=permit,
            )
        assert conflict.value.body["code"] == "fresh_task_required"
        with pytest.raises(Failure):
            store.independent(
                db, assessment, opened["id"], resolve=evaluated, authorize=permit
            )
        variant_train = store.create(
            db,
            ctx,
            variant,
            {**shared, "source": variant["id"]},
            "train-2",
            resolve=resolver,
            authorize=permit,
        )
        store.observe(
            db,
            ctx,
            variant_train["id"],
            "seen-1",
            {"kind": "shown", "tools": ["cart"]},
            authorize=permit,
            resolve=resolver,
        )
        with pytest.raises(Failure):
            store.observe(
                db,
                ctx,
                variant_train["id"],
                "bad",
                {"kind": [], "tools": ["cart"]},
                authorize=permit,
                resolve=resolver,
            )
        assert not store.independent(
            db, assessment, exam["id"], resolve=evaluated, authorize=permit
        )
        assert (
            store.read(db, assessment, exam["id"], resolve=evaluated, authorize=permit)[
                "id"
            ]
            == exam["id"]
        )

    from services.courses.engine.deeptutor import mastery as native
    from services.courses.learning import mastery
    from services.courses.tests.test_mastery_authoring import Study

    options = []

    class ScopedStudy(Study):
        def create(self, binding, topic):
            result = super().create(binding, topic)
            self.maps[binding] = result["state"]
            return result

        def turn(self, binding, **kwargs):
            options.extend(self.guard.tool_options())
            return super().turn(binding, **kwargs)

    monkeypatch.setattr(native, "MasteryAdapter", ScopedStudy)
    monkeypatch.setenv("COURSES_DEEPTUTOR_EDITIONS", library_lab)
    with connect() as db:
        lesson = session.enrollment(
            db,
            learner,
            library_lab,
            teacher,
            [*manifest["requiredCapabilities"], "mastery.v1"],
        )
    assert mastery.tick() and mastery.tick()
    assert any(o["source"] == ref and o["units"] == ["s", "m"] for o in options)
    assert all("play" not in o["actions"] for o in options)
    assert all(o["source"]["id"] != "learning-demo:F2-graph" for o in options)
    assert lesson["id"]

    a = actors["learner"]
    grant = {
        "collectionId": programs.COLLECTION,
        "ref": programs.ref("F1-ruler"),
        "recipient": {"application": a["app_id"], "tenant": a["tenant_id"]},
        "rights": [],
        "expectedPolicyRevision": 2,
    }
    with library.client(os.environ, "editor") as editor:
        editor.call(
            "setGrant",
            {**grant, "rights": ["discover", "display", "teach", "model"]},
            key=uid(),
        )
        try:
            with connect() as db:
                assert store.read(
                    db, ctx, opened["id"], resolve=resolver, authorize=permit
                )
                with pytest.raises(Failure):
                    store.read(
                        db,
                        other,
                        borrowed["id"],
                        resolve=peer_resolver,
                        authorize=permit,
                    )
                with pytest.raises(Failure):
                    store.publish(
                        db,
                        author_ctx,
                        "teach-only",
                        0,
                        ref,
                        shared,
                        resolve=author_resolver,
                        authorize=author_permit,
                        approve=approved,
                        library_release=released,
                    )
        finally:
            editor.call(
                "setGrant",
                {**grant, "rights": list(programs.RIGHTS), "expectedPolicyRevision": 3},
                key=uid(),
            )
        editor.call("setGrant", {**grant, "expectedPolicyRevision": 4}, key=uid())
        try:
            with connect() as db:
                for ident in (opened["id"], variant_train["id"]):
                    with pytest.raises(Failure):
                        store.read(db, ctx, ident, resolve=resolver, authorize=permit)
        finally:
            editor.call(
                "setGrant",
                {**grant, "rights": list(programs.RIGHTS), "expectedPolicyRevision": 5},
                key=uid(),
            )
        release_grant = {**grant, "ref": released["ref"], "expectedPolicyRevision": 6}
        editor.call("setGrant", release_grant, key=uid())
        try:
            with connect() as db:
                assert store.read(
                    db, ctx, opened["id"], resolve=resolver, authorize=permit
                )
                with pytest.raises(Failure):
                    store.read(
                        db,
                        other,
                        borrowed["id"],
                        resolve=peer_resolver,
                        authorize=permit,
                    )
        finally:
            editor.call(
                "setGrant",
                {
                    **release_grant,
                    "rights": ["discover", "store", "display", "derive", "review"],
                    "expectedPolicyRevision": 7,
                },
                key=uid(),
            )
