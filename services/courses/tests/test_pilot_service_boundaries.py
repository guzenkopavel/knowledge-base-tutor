"""AC-21–23, 28–29, 41–43: one owned lab, real service authorization and HTTP.

Historical cohort rows are synthetic fixtures; publishing, consent, review,
reporting and Library access use the production operations. No model is called.
"""

import os
from copy import deepcopy

import psycopg
import pytest

from scripts.learning_lab import library, programs
from scripts.learning_lab.fixtures import lab_actors, seed
from services.courses.contracts import Failure
from services.courses.http.auth import authorize
from services.courses.learning import assessment, effectiveness, publication, session
from services.courses.learning.catalog.profiles import Ref
from services.courses.learning.library import Library
from services.courses.learning.port import Observation
from services.courses.storage import connect
from services.courses.tests import test_mastery_authoring as authoring_tests
from services.courses.tests.test_learning_effectiveness import PLAN, cohort

owned_library_lab = authoring_tests.library_lab


def publish(manifest, expected):
    with library.client(os.environ, "courses", "learner") as reader:
        preview = publication.prepare(
            manifest,
            Library(reader, programs.supports),
            families=programs.families(),
            capabilities=manifest["requiredCapabilities"],
        )
    assert preview.ready, preview.gaps
    with connect() as db:
        author = authorize(db, "a", lab_actors()["author"]["tenant_id"], "author", 1)
        return publication.publish(
            db, author, preview, expected=expected, fingerprint=preview.fingerprint
        )


def test_pilot_service_boundaries(owned_library_lab, monkeypatch):
    # The fixture has already started the only permitted instance.
    import scripts.learning_lab.bootstrap as bootstrap_module
    import scripts.learning_lab.database as database_module

    def no_second_instance(*args, **kwargs):
        raise AssertionError("Unexpected second lab instance")

    monkeypatch.setattr(bootstrap_module, "start", no_second_instance)
    monkeypatch.setattr(database_module, "start", no_second_instance)
    manifest = programs.mastery_programs()["mobile-appsec"]
    manifest["edition"] = "pilot-service-appsec-1"
    repeat = deepcopy(manifest["steps"]["transfer"])
    placement = deepcopy(manifest["placements"]["transfer-prompt"])
    placement["resource"] = programs.ref("dt3-notification-check")
    manifest["placements"]["repeat-prompt"] = placement
    repeat.update(
        mode="review",
        variant=Ref("dt3-notification-check").wire(),
        placements=["repeat-prompt"],
    )
    manifest["steps"]["repeat"] = repeat
    manifest["steps"]["transfer"]["transitions"]["success"] = "repeat"
    ninth = programs.mastery_programs()["physics-9"]
    ks3 = ks3_manifest()
    with library.client(os.environ, "editor") as editor:
        library.install(editor, [manifest, ninth, ks3], programs.materials())
    edition = publish(manifest, 0)
    ninth_id = publish(ninth, 0)
    ks3_id = publish(ks3, 0)
    next_manifest = deepcopy(manifest)
    next_manifest["edition"] = "pilot-service-appsec-2"
    next_edition = publish(next_manifest, 1)

    actors = lab_actors()
    scope = ("a", actors["learner"]["tenant_id"])
    # Both immutable editions retain the same approved English explanation.
    with connect() as db:
        learner = authorize(db, *scope, actors["learner"]["subject_id"], 1)
        first = publication.edition(db, learner, edition)["manifest"]
        second = publication.edition(db, learner, next_edition)["manifest"]
        assert (
            first["placements"]["example-visibility-en"]
            == second["placements"]["example-visibility-en"]
        )
        assert first["placements"]["example-visibility-en"]["language"] == "en"
    with psycopg.connect(os.environ["KNOWLEDGE_LIBRARY_DSN"]) as db:
        for i in range(1, 21):
            db.execute(
                "INSERT INTO service_subject_grants VALUES(%s,%s,'courses',%s)",
                (*scope, f"person{i}"),
            )
    with connect() as db:
        author = authorize(db, *scope, "author", 1)
        teacher = authorize(db, *scope, actors["teacher"]["subject_id"], 1)
        revision = cohort(db, scope, teacher.subject, published=(edition, manifest))
        db.execute(
            """INSERT INTO learning_enrollments(id,app_id,tenant_id,subject_id,edition_id,teacher,stage,state)
            SELECT 'prior',app_id,tenant_id,subject_id,%s,teacher,'complete','{}'
            FROM learning_enrollments WHERE id='e1'""",
            (next_edition,),
        )
        db.execute(
            "INSERT INTO learning_credits VALUES('homework1',1,'prior','visibility',false)"
        )
        learner = authorize(db, *scope, "person1", 1)
    plan = PLAN.model_copy(update={"edition": edition})

    def report(**changes):
        return effectiveness.summary(author, plan.model_copy(update=changes))

    with pytest.raises(Failure):
        effectiveness.summary(learner, plan)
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
    assert (
        result["admission"] == "publication-only"
        and not result["causal"]
        and not result["ranking"]
    )
    assert "person1" not in repr(result)
    assert report(edition=next_edition)["outcomes"]["state"] == "unmeasured"
    assert report(baseline="unknown")["growth"] == "unknown"
    with connect() as db:
        effectiveness.consent(
            db, learner, "e1", "practice1", plan.placement, allowed=False
        )
        correction = Observation(
            criterionId="visibility",
            revision=revision,
            part="part",
            level="incorrect",
            assistance=[],
            uncertain=False,
            reason="corrected",
        )
        assessment.revise(
            db,
            teacher,
            "e2",
            "homework2",
            "visibility",
            1,
            "appeal",
            correction=correction,
        )
    assert report()["outcomes"]["learners"] == 19
    assert report()["outcomes"]["assessment"]["succeeded"] == 10

    # A real Library revocation is observed without waiting for a notification.
    with library.client(os.environ, "editor") as editor:
        editor.call(
            "setGrant",
            {
                "collectionId": programs.COLLECTION,
                "recipient": {"application": "a", "tenant": scope[1]},
                "ref": manifest["placements"][plan.placement]["resource"],
                "rights": ["discover"],
                "expectedPolicyRevision": 2,
            },
            key="pilot-revoke-practice",
        )
    assert report()["outcomes"]["state"] == "unmeasured"

    # Restore access before validating and publishing the next editions.
    with library.client(os.environ, "editor") as editor:
        editor.call(
            "setGrant",
            {
                "collectionId": programs.COLLECTION,
                "recipient": {"application": "a", "tenant": scope[1]},
                "ref": manifest["placements"][plan.placement]["resource"],
                "rights": list(programs.RIGHTS),
                "expectedPolicyRevision": 3,
            },
            key="pilot-restore-practice",
        )

    # Real publications share M5, then publish revision 2 without mutating old placements.
    method_editions = {}
    for name in ("physics-intro", "mobile-appsec"):
        m = programs.mastery_programs()[name]
        step = m["steps"]["practice"]
        assert step["method"] == Ref("M5").wire()
        with connect() as db:
            session.policy(db, author, step)
        bad = deepcopy(m)
        bad["steps"]["practice"]["maxRepeats"] = 3
        with library.client(os.environ, "courses", "learner") as reader:
            rejected = publication.prepare(
                bad,
                Library(reader, programs.supports),
                families=programs.families(),
                capabilities=m["requiredCapabilities"],
            )
        assert not rejected.ready and any(
            "repeat_limit" in gap for gap in rejected.gaps
        )
        # A marked answer on the independent probe is forbidden.
        bad = deepcopy(m)
        probe = "probe" if name == "physics-intro" else "homework"
        bad["placements"][bad["steps"][probe]["placements"][0]]["assists"] = [
            m["steps"][probe]["criteria"][0]
        ]
        with library.client(os.environ, "courses", "learner") as reader:
            rejected = publication.prepare(
                bad,
                Library(reader, programs.supports),
                families=programs.families(),
                capabilities=m["requiredCapabilities"],
            )
        assert not rejected.ready and any("disclosure" in gap for gap in rejected.gaps)
        m["edition"] += "-method-2"
        m["steps"]["practice"]["method"] = Ref("M5", 2).wire()
        m["steps"]["practice"]["maxRepeats"] = 0
        m["steps"]["practice"]["transitions"]["difficulty"] = "@pause"
        with connect() as db:
            current = db.execute(
                "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
                (*scope, name),
            ).fetchone()[0]
        new_id = publish(m, current)
        method_editions[name] = new_id
        with connect() as db:
            old = publication.edition(
                db, learner, edition if name == "mobile-appsec" else owned_library_lab
            )
            assert old["manifest"]["steps"]["practice"]["method"] == Ref("M5").wire()
            assert (
                publication.edition(db, learner, new_id)["manifest"]["steps"][
                    "practice"
                ]["method"]
                == Ref("M5", 2).wire()
            )
    with connect() as db:
        db.execute(
            "INSERT INTO learning_method_blocks(app_id,tenant_id,method,revision,reason) VALUES(%s,%s,'M5',1,'Проверка отзыва')",
            scope,
        )
        with pytest.raises(Failure):
            session.policy(db, author, manifest["steps"]["practice"])
        session.policy(db, author, {"method": Ref("M5", 2).wire()})
    # Revoking a method blocks a real new transition on a pinned old edition.
    # A separate published revision remains usable.
    with connect() as db:
        old_ed = publication.edition(db, learner, owned_library_lab)
        old = session.enrollment(
            db,
            learner,
            owned_library_lab,
            teacher.subject,
            old_ed["manifest"]["requiredCapabilities"],
        )
        with pytest.raises(Failure):
            session.enter(db, learner, old, old_ed, "practice", "Проверка отзыва")
        assert not db.execute(
            "SELECT 1 FROM learning_attempts WHERE enrollment=%s AND step='practice'",
            (old["id"],),
        ).fetchone()
        new_ed = publication.edition(db, learner, method_editions["physics-intro"])
        new = session.enrollment(
            db,
            learner,
            new_ed["id"],
            teacher.subject,
            new_ed["manifest"]["requiredCapabilities"],
        )
        # Simulate the completed preceding step before entering practice.
        db.execute(
            "UPDATE learning_attempts SET closed=true WHERE enrollment=%s AND NOT closed",
            (new["id"],),
        )
        session.enter(db, learner, new, new_ed, "practice", "Новая редакция")
    # Keep independent checks running within the same owned instance if one
    # section fails, so diagnosis does not require a new database per section.
    import traceback

    failures = []
    for label, check in (
        (
            "published courses",
            lambda: course_boundaries(owned_library_lab, ninth_id, ks3_id),
        ),
        ("Library contracts", library_boundaries),
        ("subscription", subscription_boundary),
    ):
        try:
            check()
        except Exception:  # noqa: BLE001 - report independent sections in one lab
            failures.append(f"{label}:\n{traceback.format_exc()}")
    assert not failures, "\n".join(failures)


def ks3_manifest():
    from services.courses.learning.curriculum import bindings

    m = programs.mastery_programs()["physics-9"]
    m.update(bindings("science-ks3", curriculum=Ref("eng-science")))
    m.update(
        course="science-ks3",
        edition="pilot-ks3",
        title="Science KS3",
        requiredCapabilities=["motion.v1", "distance-graph"],
    )
    step = m["steps"]["diagnostic"]
    step.update(
        module="science-ks3",
        view="distance-graph",
        variant=Ref("dt3-distance-a").wire(),
        criteria=["stop", "mean-speed"],
        transitions={
            "success": "@finish",
            "difficulty": "@pause",
            "decline": "@pause",
            "pause": "@pause",
            "exhausted": "@pause",
        },
    )
    placement = m["placements"]["diagnostic-prompt"]
    placement.update(goal="read", resource=programs.ref("dt3-distance-a"))
    m["steps"] = {"diagnostic": step}
    m["placements"] = {"diagnostic-prompt": placement}
    return m


def course_boundaries(intro_id, ninth_id, ks3_id):
    """Two saved placements and a real source decision reused only by its mapping."""
    from services.courses.learning import curriculum, executor, profiles, progress
    from services.courses.learning.catalog.profiles import ENGLAND
    from services.courses.tests.test_learning_session import answer

    people = lab_actors()
    learner_info = people["learner"]
    with connect() as db:
        learner = authorize(
            db,
            learner_info["app_id"],
            learner_info["tenant_id"],
            learner_info["subject_id"],
            1,
        )
        teacher = people["teacher"]["subject_id"]
        intro = publication.edition(db, learner, intro_id)["manifest"]
        ninth = publication.edition(db, learner, ninth_id)["manifest"]
        scene6, scene9 = (
            intro["placements"]["watch-V1"],
            ninth["placements"]["watch-V1"],
        )
        assert scene6["resource"] == scene9["resource"]
        assert scene6["goal"] != scene9["goal"]
        with executor.gateway(learner) as gateway:
            assert gateway.inspect({"six": scene6, "nine": scene9}) == {
                "six": True,
                "nine": True,
            }
        six = session.enrollment(
            db, learner, intro_id, teacher, intro["requiredCapabilities"]
        )
        nine = session.enrollment(
            db, learner, ninth_id, teacher, ninth["requiredCapabilities"]
        )
        assert six["edition_id"] == intro_id and nine["edition_id"] == ninth_id
        # Editing a draft copy cannot change either published placement.
        draft = deepcopy(intro)
        draft["placements"] = dict(reversed(list(draft["placements"].items())))
        del draft["placements"]["watch-V1"]
        assert (
            publication.edition(db, learner, intro_id)["manifest"]["placements"][
                "watch-V1"
            ]
            == scene6
        )
        assert (
            publication.edition(db, learner, ninth_id)["manifest"]["placements"][
                "watch-V1"
            ]
            == scene9
        )

    f1 = seed()["motion"]["F1"]
    assert curriculum.presentation(f1, "distance-graph")["points"] == [
        [0, 0],
        [2, 6],
        [4, 6],
        [6, 10],
    ]
    assert curriculum.presentation(f1, "graph")["points"] == [
        [0, 0],
        [2, 6],
        [4, 6],
        [6, 2],
    ]
    ru = curriculum.school_options("RU", "6", "Физика")
    assert not ru["options"] and ru["general"]
    assert curriculum.school_options(
        "England", "Year 6", "Science", programme=Ref("eng-science")
    )["options"]
    choices = curriculum.school_options("England", "Year 9", "Science")
    assert choices["needsChoice"] and choices["options"][0]["stage"] == "KS3"
    assert choices["options"][0]["years"] == []
    assert ENGLAND.stage("Year 13") == "Sixth Form"
    assert curriculum.profile("mobile-appsec").kind == "professional"
    with connect() as db:
        settings = profiles.load(db, learner)
        profiles.configure(db, learner, settings.version, answer="ru", explanation="ru")
    with connect() as db:
        settings = profiles.load(db, learner)
        profiles.configure(db, learner, settings.version, answer="en", explanation="en")
        assert (
            publication.edition(db, learner, intro_id)["manifest"]["profile"]
            == intro["profile"]
        )

    caps = ["motion.v1", "distance-graph"]
    with connect() as db:
        source = session.enrollment(db, learner, ks3_id, teacher, caps)
    answer(learner, source["id"], {"stop": "1–2 с", "mean-speed": "1,67 м/с"})
    assert executor.tick()
    with connect() as db:
        view = progress.Progress.model_validate(progress.report(db, learner))
        course = next(c for c in view.courses if c.enrollmentId == source["id"])
        target = next(c for c in course.comparisons if c.editionId == ninth_id)
        goals = {g.requirementId: g for g in target.goals}
        assert goals["motion-mean"].confirmed
        assert not goals["motion-vector"].confirmed
        previous = progress.confirm(
            db,
            learner,
            source["id"],
            course.version,
            ninth_id,
            teacher,
            ninth["requiredCapabilities"],
        )
    with connect() as db:
        view = progress.Progress.model_validate(progress.report(db, learner))
        target = next(c for c in view.courses if c.enrollmentId == previous["id"])
        mean = next(g for g in target.goals if g.requirementId == "motion-mean")
        assert mean.confirmed
        proof = mean.criteria[0].history[0]
        assessment.revise(
            db,
            authorize(db, *learner.scope, teacher, 1),
            source["id"],
            proof.submissionId,
            "mean-speed",
            proof.decisionRevision,
            "Повторная проверка",
        )
    with connect() as db:
        view = progress.Progress.model_validate(progress.report(db, learner))
        target = next(c for c in view.courses if c.enrollmentId == previous["id"])
        assert not next(
            g for g in target.goals if g.requirementId == "motion-mean"
        ).confirmed
        assert view.independentWorks == 1


def library_boundaries():
    """Exercise Library v1 with independent registered products and durable receipts."""
    from contextlib import ExitStack
    from hashlib import sha256
    from secrets import token_urlsafe
    from uuid import uuid4

    from services.common.register import register
    from services.knowledge_library.client import Client
    from services.knowledge_library.tests import test_budget as budget
    from services.knowledge_library.tests import test_catalog as catalog
    from services.knowledge_library.tests import test_delivery as delivery
    from services.knowledge_library.tests import test_graph as graph
    from services.knowledge_library.tests import test_isolation as isolation
    from services.knowledge_library.tests import test_revisions as revisions
    from services.knowledge_library.wire import ROUTES

    dsn = os.environ["KNOWLEDGE_LIBRARY_DSN"]

    def clients(stack):
        result = {}
        for tag in ("P", "Q"):
            app = tag + uuid4().hex
            token = token_urlsafe(32)
            with psycopg.connect(dsn) as db:
                register(
                    db,
                    {
                        "app_id": app,
                        "config_revision": 1,
                        "config": {},
                        "tenants": ["school", "other"],
                        "credential": {
                            "sha256": sha256(token.encode()).hexdigest(),
                            "principal": "product",
                            "permissions": sorted(
                                {r[2]["x-permission"] for r in ROUTES.values()}
                            ),
                            "tenants": ["school", "other"],
                        },
                    },
                )
                for suffix, tenant, subject in (
                    ("", "school", "same"),
                    ("2", "school", "peer"),
                    ("3", "other", "same"),
                    ("4", "school", "unknown"),
                ):
                    if suffix != "4":
                        db.execute(
                            "INSERT INTO service_subject_grants VALUES(%s,%s,'product',%s)",
                            (app, tenant, subject),
                        )
                    result[tag + suffix] = stack.enter_context(
                        Client(
                            os.environ["LIBRARY_URL"],
                            token,
                            tenant,
                            subject,
                            timeout=30,
                        )
                    )
            result[tag + "id"] = app
        return result

    def scenario(c):
        p = c["P"]
        cid = isolation.scope(c, "shared", budget.GRANTS)
        doc = {**isolation.resource(cid), "rights": [*isolation.RIGHTS, "model"]}
        source = isolation.write(p, "importRevision", doc)["ref"]
        budget.configure(p, "total")
        budget.configure(p, "course", parentBudgetId="total")
        request = {
            "collectionId": cid,
            "inputs": [source],
            "role": "explain",
            "format": "text",
            "purpose": "display",
            "language": "en",
            "depth": "intro",
            "policy": "local",
            "budgetId": "course",
            "signal": "request",
            "task": "generate",
        }
        return p, dsn, doc, request

    # AC-41: real registered applications, same local subject and operation key.
    for visibility in ("shared", "tenant", "personal"):
        with ExitStack() as stack:
            isolation.test_isolation(clients(stack), visibility)
    with ExitStack() as stack:
        isolation.test_private_derivative_and_binary(clients(stack))
    with ExitStack() as stack:
        catalog.test_link_without_copy(clients(stack))
    # The reused test contracts below run through real registered HTTP clients.
    # Each graph has its own collection and independent operation keys.
    for check in (
        graph.test_no_evidence_no_display,
        graph.test_merge_split_and_cycles,
        graph.test_partial_criteria_and_observed_action,
        graph.test_visual_description_and_multi_resource_graph,
        revisions.test_suspend_nested_derivative,
    ):
        with ExitStack() as stack:
            c = clients(stack)
            check(graph.lab.__wrapped__(c))
    for reverse in (False, True):
        with ExitStack() as stack:
            c = clients(stack)
            graph.test_suggestions_and_rejection(graph.lab.__wrapped__(c), reverse)
    with ExitStack() as stack:
        c = clients(stack)
        graph.test_translation_and_subject_visibility(graph.lab.__wrapped__(c), c)
    with ExitStack() as stack:
        c = clients(stack)
        revisions.test_two_editions_and_counterexample(graph.lab.__wrapped__(c), c)
    for check in (
        delivery.test_three_projections,
        delivery.test_revocation_after_first_chunk,
    ):
        with ExitStack() as stack:
            check(clients(stack), (os.environ["LIBRARY_URL"], dict(os.environ)))
    # AC-21: two course requests share the approved A2 explanation.
    with ExitStack() as stack:
        from services.knowledge_library import worker
        from services.knowledge_library.tests.test_graph import decide, propose

        c = clients(stack)
        p, _, doc, request = scenario(c)
        cid = request["collectionId"]
        common = {
            "collectionId": cid,
            "revision": 1,
            "language": "ru",
            "rights": isolation.RIGHTS,
        }
        concept = isolation.write(
            p,
            "importRevision",
            {
                **common,
                "kind": "concept",
                "objectId": "privacy",
                "title": "Видимость",
                "aliases": [],
            },
        )["ref"]
        evidence = isolation.write(
            p,
            "importRevision",
            {
                **doc,
                "kind": "source",
                "objectId": "A2-source",
                "origin": "A-17",
            },
        )["ref"]
        target = isolation.write(
            p,
            "importRevision",
            {
                **common,
                "kind": "knowledge",
                "objectId": "A2",
                "title": "Запрет превью",
                "knowledge": {
                    "concept": concept,
                    "statement": "Скрывать текст и превью",
                    "conditions": "Чужая сессия",
                    "limits": "А-17",
                    "knowledgeType": "rule",
                    "evidence": [
                        {"source": evidence, "location": "p1", "basis": "Условия"}
                    ],
                },
            },
        )["ref"]
        explanation = isolation.write(
            p,
            "importRevision",
            {
                **doc,
                "objectId": "A2-explanation",
                "asset": {
                    "kind": "inline",
                    "representation": "original",
                    "text": "В чужой сессии скрывать текст и превью.",
                },
            },
        )["ref"]
        decide(p, target)
        decide(p, explanation, linkId=propose(p, explanation, target, "explain"))
        request = {
            **request,
            "inputs": [explanation],
            "target": target,
            "role": "translation",
            "task": "translate",
        }

        def translate(text, decision):
            first = isolation.write(p, "enrich", request)
            second = isolation.write(p, "enrich", {**request, "signal": "curator"})
            assert budget.job(first) == budget.job(second)
            worker.tick(
                worker.SyntheticProvider(dsn, text=text),
                dsn=dsn,
                work_id=budget.job(first),
            )
            draft = budget.status(p, first)
            assert draft["state"] == "review"
            isolation.write(
                p,
                "review",
                {
                    "ref": draft["ref"],
                    "linkId": draft["linkId"],
                    "action": decision,
                    "purpose": "display",
                    "reason": "Сверка запрета превью",
                },
            )
            assert budget.status(p, first)["state"] == budget.status(p, second)["state"]
            return draft

        wrong = translate("Hide the text.", "reject")
        isolation.denied(p.call, "read", {**isolation.USE, "ref": wrong["ref"]})
        assert p.call("read", {**isolation.USE, "ref": explanation})["text"]
        fixed = translate("Hide both the text and preview.", "approve")
        assert budget.job(fixed) != budget.job(wrong)
        entry = p.call(
            "resolve",
            {
                **isolation.USE,
                "refs": [target],
                "role": "translation",
                "language": "en",
            },
        )["items"][0]
        assert entry["item"]["coverage"]["covered"] == [fixed["linkId"]]
        assert len(entry["knowledge"]["evidence"]) == 1
    # AC-22: distinct requests for one narration, cancel one, exhaust and
    # replenish budget, recover the supplier receipt without a second dispatch.
    with ExitStack() as stack:
        budget.test_budget_limits_crash_and_lease(scenario(clients(stack)))
    # AC-42: unknown supplier receipt, changed body conflict, late revocation.
    with ExitStack() as stack:
        c = clients(stack)
        budget.test_concurrent_requests_and_receipts(scenario(c), c)
    with ExitStack() as stack:
        c = clients(stack)
        budget.test_unknown_receipt_and_late_revoke(scenario(c), c)

    # AC-23: start dispatch for revision 1, change source and revoke its
    # visibility before attaching the paid result. Independent materials survive.
    from services.knowledge_library import worker

    with ExitStack() as stack:
        c = clients(stack)
        p, _, doc, request = scenario(c)
        independent = [
            isolation.write(
                p,
                "importRevision",
                {
                    **doc,
                    "objectId": name,
                    "asset": {
                        "kind": "inline",
                        "representation": "original",
                        "text": programs.UNITS[name][1],
                    },
                },
            )["ref"]
            for name in ("A1", "A3")
        ]
        dependent = isolation.write(
            p,
            "importRevision",
            {
                **doc,
                "objectId": "A2-derived",
                "dependencies": request["inputs"],
            },
        )["ref"]
        assert p.call("read", {**isolation.USE, "ref": dependent})["text"]
        receipt = isolation.write(p, "enrich", request, "old")
        wid = budget.job(receipt)
        provider = worker.SyntheticProvider(dsn, charge=75)
        lease = worker.claim(dsn, provider, work_id=wid)
        assert worker.start_dispatch(dsn, lease)
        paid = provider.send(lease["provider_key"], lease["request"], lease["reserved"])
        isolation.write(
            p,
            "importRevision",
            {
                **doc,
                "revision": 2,
                "asset": {
                    "kind": "inline",
                    "text": "Новое условие о заголовках",
                    "representation": "original",
                },
            },
        )
        isolation.write(
            p,
            "setGrant",
            {
                "collectionId": request["collectionId"],
                "recipient": {"application": c["Pid"], "tenant": "school"},
                "ref": request["inputs"][0],
                "rights": ["discover"],
                "expectedPolicyRevision": 1,
            },
        )
        worker.settle(dsn, lease, paid)
        worker.attach(dsn, lease)
        state, reserved, charged, _, result, calls = budget.audit(dsn, wid)
        assert (state, reserved, charged, result, calls) == ("stale", 0, 75, None, 1)
        isolation.denied(p.call, "read", {**isolation.USE, "ref": dependent})
        for ref in independent:
            assert p.call("read", {**isolation.USE, "ref": ref})["text"]


def subscription_boundary():
    """AC-43: use the real Courses gateway and its registered subscription."""
    from services.courses.learning import subscription
    from services.courses.learning.executor import gateway
    from services.knowledge_library.tests.test_graph import decide, propose
    from services.knowledge_library.tests.test_isolation import RIGHTS, resource, write

    actors = lab_actors()
    scope = ("a", actors["learner"]["tenant_id"])
    with connect() as db:
        learner = authorize(db, *scope, actors["learner"]["subject_id"], 1)
        foreign = authorize(
            db,
            actors["foreign"]["app_id"],
            actors["foreign"]["tenant_id"],
            actors["foreign"]["subject_id"],
            1,
        )
    from services.courses.storage import digest

    sub = digest([*learner.owner[:2], "courses", learner.subject])
    cid = "pilot-subscription-boundary"
    with library.client(os.environ, "editor") as editor:
        write(
            editor,
            "createCollection",
            {"collectionId": cid, "title": "Проверка отзыва", "visibility": "shared"},
        )
        for index, actor in enumerate((learner, foreign)):
            write(
                editor,
                "setGrant",
                {
                    "collectionId": cid,
                    "recipient": {"application": actor.app, "tenant": actor.tenant},
                    "rights": [*RIGHTS, "review", "teach", "assess", "link", "model"],
                    "expectedPolicyRevision": index,
                },
            )
        common = {
            "collectionId": cid,
            "revision": 1,
            "language": "ru",
            "rights": RIGHTS,
        }
        concept = write(
            editor,
            "importRevision",
            {
                **common,
                "kind": "concept",
                "objectId": "topic",
                "title": "Ось",
                "aliases": [],
            },
        )["ref"]
        ref = write(editor, "importRevision", resource(cid))["ref"]
        decide(editor, ref, linkId=propose(editor, ref, concept, "explain"))
        placement = {
            "resource": ref,
            "knowledge": concept,
            "format": "text",
            "role": "explain",
            "purpose": "display",
            "language": "ru",
        }
        with connect() as db:
            subscription.track(db, learner, sub, "card", "citation", placement)
            subscription.track(
                db, learner, sub, "evaluation.visibility", "evaluation", placement
            )
        with gateway(learner, subscribe=True) as own, gateway(foreign) as other:
            before = subscription.reconcile(learner, own.client, sub)
            assert own.read(placement)["text"] and other.read(placement)["text"]
            revised = write(
                editor,
                "importRevision",
                {
                    **resource(cid),
                    "revision": 2,
                    "asset": {
                        "kind": "inline",
                        "representation": "original",
                        "text": "Новое условие видимости",
                    },
                },
            )["ref"]
            assert revised["revision"] == 2
            assert own.read(placement)["text"] == "Движение"
            write(
                editor,
                "setGrant",
                {
                    "collectionId": cid,
                    "ref": ref,
                    "recipient": {"application": learner.app, "tenant": learner.tenant},
                    "rights": [],
                    "expectedPolicyRevision": 2,
                },
            )
            with pytest.raises(Failure):
                own.read(placement, 2)
            assert other.read(placement)["text"]
            events = own.client.call("events", id=sub, after=before)["events"]
            assert events
            after = subscription.catch_up(learner, own.client, sub)
            with connect() as db:
                assert subscription.accept(db, learner, sub, events) == after
                assert db.execute(
                    "SELECT bool_and(stale) FROM learning_dependencies WHERE subscription=%s",
                    (sub,),
                ).fetchone() == (True,)
            write(
                editor,
                "setGrant",
                {
                    "collectionId": cid,
                    "ref": ref,
                    "recipient": {"application": learner.app, "tenant": learner.tenant},
                    "rights": RIGHTS,
                    "expectedPolicyRevision": 3,
                },
            )
            # Inject only an event gap in the disposable database, not rights.
            with psycopg.connect(os.environ["KNOWLEDGE_LIBRARY_DSN"]) as db:
                db.execute(
                    "DELETE FROM library_events WHERE subscription=%s AND sequence=%s",
                    (sub, after + 1),
                )
            assert subscription.catch_up(learner, own.client, sub) == after + 1
            assert own.read(placement)["text"] and other.read(placement)["text"]
            with connect() as db:
                assert db.execute(
                    "SELECT bool_or(stale) FROM learning_dependencies WHERE subscription=%s",
                    (sub,),
                ).fetchone() == (False,)
