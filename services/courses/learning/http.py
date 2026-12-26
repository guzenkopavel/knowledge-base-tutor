"""Authenticated v2 endpoints. All identities and versions come from Courses."""

import json
import os
import re
from secrets import compare_digest

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from ..contracts import Failure
from ..http.app import COOKIE, session_info
from ..http.auth import require, resolve
from ..storage import connect, digest
from . import (
    contracts,
    mastery,
    profiles,
    progress,
    release,
    session,
    views,
    voice,
    work,
)
from .executor import gateway


def check_access(actor, eid, pid=None):
    with connect() as db:
        e, ed, _, step = session.context(db, actor, eid)
        session.policy(db, actor, step)
        keys = ed["compiled"][e["state"]["step"]]["placements"]
        if pid and pid not in keys:
            raise Failure()
        required = {
            k: ed["manifest"]["placements"][k]
            for k in keys
            if k in {pid, e["state"]["prompt"]}
        }
    with gateway(actor) as lib:
        if not all(lib.inspect(required).values()):
            raise Failure(409, "paused")


def write(db, actor, name, params, data, version, draft, programs):
    if name in {"appeal", "review", "portfolio", "confirmReview"}:
        from . import reviews

        return reviews.apply(db, actor, params["id"], version, name, data)
    if name == "configure":
        settings = profiles.configure(
            db,
            actor,
            version,
            **{k: v for k, v in data.items() if k not in {"consent", "version"}},
        )
        return {"resourceId": None, "version": settings.version}
    if name == "schedule":
        from . import plan

        return plan.save(db, actor, data, version, programs)
    eid = params.get("id")
    if name == "enroll":
        args = data["editionId"], data["teacherId"], data["capabilities"]
        source = data.get("previousEnrollmentId")
        e = (
            progress.confirm(db, actor, source, version, *args)
            if source
            else session.enrollment(db, actor, *args)
        )
        return {"resourceId": e["id"], "version": e["version"]}
    if name == "preview":
        from . import previews

        return previews.save(db, actor, draft, data)
    if name == "act":
        return session.act(db, actor, eid, version, data)
    if name == "note":
        return views.note(db, actor, eid, version, data)
    if name in {"share", "declineEdit"}:
        e = work.owner(db, actor, eid)
        work.check(
            e["version"] == version
            and e["generation"] == data["generation"]
            and e["stage"] == "answer"
            and not e["frozen"]
        )
        aid = data["attemptId"]
        a = work.active(db, e, aid)
        work.check(a["mode"] == "training")
        if name == "share":
            part = data["part"]
            fragment = work.selection(db, actor, eid, aid, part, data["attachments"])
            work.check(part in a["criteria"])
            text = fragment["text"].strip().rstrip(".") + "."
            ident = work.propose(
                db, actor, eid, aid, e["teacher"], fragment, text, [part]
            )
        else:
            ident = params["editId"]
            work.decline_edit(db, actor, eid, aid, ident)
        return {
            "resourceId": ident,
            "version": work.event(db, e, name, {"edit": ident}),
        }
    raise Failure(409, "capability_missing")


def dispatch(request, name, data):
    if name == "mastery":
        from .mastery_guard import read_scope

        with read_scope():
            return _dispatch(request, name, data)
    return _dispatch(request, name, data)


def _dispatch(request, name, data):
    params = request.path_params
    eid = params.get("id")
    token = request.cookies.get(COOKIE, "")
    writable = release.writable()
    programs = getattr(request.app.state, "learning", None)
    native_schedules = None
    if name == "plan":
        from . import plan

        with connect() as db:
            actor = resolve(db, token)
            release.pilot(request, actor)
            require(actor, "learn")
        native_schedules = plan.refresh_native(actor)
    with connect() as db:
        actor = resolve(db, token)
        release.pilot(request, actor)
        if name == "records":
            from . import reviews

            return reviews.records(db, actor)
        if name == "explanationReviews":
            from . import explanation_review

            return explanation_review.reviews(db, actor)
        if "review" in actor.grants and name == "operation":
            return work.lookup(db, actor, params["key"])
        editor = "publish" in actor.grants and "learn" not in actor.grants
        if not (
            editor
            and name
            in {
                "capabilities",
                "catalog",
                "preview",
                "draftReport",
                "retryDraft",
                "operation",
            }
        ):
            require(
                actor, {"publish": "publish", "review": "review", "explanationResolve": "review"}.get(name, "learn")
            )
        if name == "preferences":
            return profiles.load(db, actor)
        if name == "masteryTransfers":
            from . import mastery_transfer

            return mastery_transfer.index(db, actor, eid)
        if name == "masteryTransferView":
            from . import mastery_transfer

            return mastery_transfer.read(db, actor, eid, params["transferId"])
        if name == "shelf":
            return views.shelf(db, actor)
        if name == "plan":
            from . import plan

            return plan.report(db, actor, programs, native_schedules)
        if name == "voiceDraft":
            return voice.draft(db, actor, eid)
        if name == "capabilities":
            return {
                "schemaVersion": "2",
                "subjects": ["motion.v1", "appsec.v1"],
                "features": ["text", "graph", "ruler", "table", "distance-graph"]
                + (
                    ["mastery.v1", "intent.v1"]
                    if os.getenv("COURSES_MASTERY_HOME")
                    else []
                )
                + [k for k in ("publish", "enroll") if release.enabled(k)],
                "writable": writable,
            }
        if name == "catalog":
            catalog = views.catalog(db, actor, request.app.state.teacher_names,
                                    programs.programs() if programs else {})
            if not release.enabled("publish" if editor else "enroll"):
                catalog["courses"] = []
            if editor:
                catalog["teachers"] = []
            return catalog
        if name == "progress":
            return progress.report(db, actor)
        if name == "operation":
            return work.lookup(db, actor, params["key"])
        if name == "schoolOptions":
            from . import intents

            return intents.school_options(
                db, actor, params["territory"], params["year"], params["subject"]
            )
        if name in {"intentView", "intentPreviewView", "intentSelection", "changeList"}:
            from . import intents

            if name == "intentView":
                from . import voice_mastery

                return {
                    **intents.view(db, actor, eid),
                    "speeches": voice_mastery.speeches(db, actor, "intent", eid),
                }
            if name == "intentPreviewView":
                return intents.preview_view(db, actor, eid, params["previewId"])
            if name == "intentSelection":
                return intents.selection(db, actor, eid)
            return intents.changes(db, actor, eid)
    if name == "draftReport":
        from . import authoring_jobs

        return authoring_jobs.public_report(actor, eid)
    if name == "mastery":
        from . import voice_mastery
        from .mastery_guard import watch_binding

        watch_binding(actor, eid)
        result = mastery.read_public(actor, eid)
        result["speeches"] = []
        if result["status"] in {"requires_review", "frozen"}:
            return result
        with connect() as db:
            from . import lesson_presentations

            result["presentations"] = lesson_presentations.view(db, actor, eid)
            result["speeches"] = voice_mastery.speeches(db, actor, "mastery", eid)
            from . import training_consent

            result["trainingConsent"] = training_consent.view(db, actor, eid)
            result["delivery"].extend(
                {
                    k: v
                    for k, v in item.items()
                    if k
                    in {
                        "deliveryId",
                        "sequence",
                        "actionId",
                        "channel",
                        "kind",
                        "fragmentId",
                        "from",
                        "to",
                    }
                }
                for item in voice_mastery.receipts(db, actor, "mastery", eid)
                if item["heard"] and item["actionId"]
            )
        if programs:
            result["visuals"] = mastery.visuals(actor, eid, programs.variants())
            with connect() as db:
                result["lessonResources"] = mastery.lesson_resources(
                    db, actor, eid, programs.variants()
                )
        return result
    if name == "lessonSpaceView":
        from . import lesson_http

        with connect() as db:
            return lesson_http.read(db, actor, eid, params["spaceId"], programs)
    if name == "lessonMeetingView":
        from . import lesson_meeting

        with connect() as db:
            return lesson_meeting.view(db, actor, eid)
    if name == "explanationReports":
        from . import explanation_review

        with connect() as db:
            return explanation_review.read(db, actor, eid)
    if name in {"meetingReview", "meetingReviews"}:
        from . import meeting_review

        with connect() as db:
            return (meeting_review.view(db, actor, eid, params["meetingId"])
                    if name == "meetingReview" else meeting_review.index(db, actor, eid))
    if name in {"intentVoiceDraft", "masteryVoiceDraft"}:
        from . import voice_mastery

        with connect() as db:
            return voice_mastery.read_draft(
                db, actor, "intent" if name == "intentVoiceDraft" else "mastery", eid
            )
    if name == "lesson":
        return views.lesson(
            actor,
            eid,
            programs.variants(),
            getattr(request.app.state, "material_titles", {}),
        )
    if name == "readAgain":
        if not re.fullmatch("[0-9]{1,10}", params["offset"]):
            raise Failure(422, "invalid_input")
        return views.again(actor, eid, params["placement"], int(params["offset"]))
    if name == "material":
        if not re.fullmatch("[0-9]{1,10}", params["offset"]):
            raise Failure(422, "invalid_input")
        return views.material(actor, eid, params["materialId"], int(params["offset"]))
    if name in {"publish", "enroll"}:
        release.require(name)
    # A frozen handoff must remain cancellable. An explicit rollback may be
    # prepared/committed while writes are stopped, with the same operator,
    # lineage and version checks as the normal transfer path.
    recovery = name == "masteryTransferMove" and data.get("action") == "cancel"
    if not writable and name in {"masteryTransferPrepare", "masteryTransferMove"}:
        from . import mastery_transfer

        if name == "masteryTransferPrepare" and data.get("rollbackOf"):
            recovery = True  # prepare() verifies the switched origin.
        elif name == "masteryTransferMove" and not recovery:
            recovery = mastery_transfer.is_rollback(actor, eid, params["transferId"])
    if not writable and not recovery:
        raise Failure(409, "paused")
    if name == "edit":
        if request.headers.get("sec-fetch-site", "same-origin") != "same-origin":
            raise Failure(403, "action_denied")
        check_access(actor, eid)
        with connect() as db:
            e = work.owner(db, actor, eid)
            edit = params["editId"]
            return {
                "id": edit,
                **work.show_edit(db, actor, eid, e["state"]["attempt"], edit),
            }
    h = request.headers
    if not compare_digest(
        h.get("x-csrf-token", "").encode(), session_info(token)["csrf"].encode()
    ):
        raise Failure(403, "action_denied")
    key = h.get("idempotency-key", "")
    tag = h.get("if-match", "")
    if not re.fullmatch("[A-Za-z0-9_-]{8,128}", key) or not re.fullmatch(
        '"[0-9]{1,18}"', tag
    ):
        raise Failure(422, "invalid_input")
    version = int(tag[1:-1])
    if name in {"masteryTransferPrepare", "masteryTransferMove"}:
        from . import mastery_transfer

        if name == "masteryTransferPrepare":
            return mastery_transfer.prepare(actor, eid, version, key, data)
        return mastery_transfer.move(actor, eid, params["transferId"], version, key, data["action"])
    if name in {"intentVoiceCall", "masteryVoiceCall"}:
        from . import voice_mastery

        with connect() as db:
            actor = resolve(db, token)
            issue = (
                voice_mastery.issue_intent
                if name == "intentVoiceCall"
                else voice_mastery.issue_mastery
            )
            from ..http.auth import hashed

            return issue(db, actor, eid, version, key, data, hashed(token))
    if name == "voiceCall":
        check_access(actor, eid)
        return voice.issue(token, eid, version, key, data)
    if name == "publish":
        from . import previews

        return previews.publish(actor, data, version, key, programs)
    fingerprint_data = (
        {
            k: v
            for k, v in data.items()
            if (k not in {"lessonSpace", "toolCapabilities", "criterionParts"} or v is not None)
            and (k != "criterionAnswers" or v not in (None, {}))
        }
        if name == "masteryTurn"
        else {k: v for k, v in data.items() if k != "criterionAnswers" or v}
        if name == "masteryDraft"
        else {k: v for k, v in data.items() if k != "restart" or v}
        if name == "masteryRecover"
        else data
    )
    fingerprint = digest(
        [eid, version, name, fingerprint_data]
        if name in {"save", "submit"}
        else [name, params, fingerprint_data, version]
    )
    with connect() as db:
        prior = db.execute(
            "SELECT fingerprint,receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
            (*actor.owner, key),
        ).fetchone()
        if prior:
            if prior[0] != fingerprint:
                if name not in {"lessonMeetingClose", "lessonMeetingResume"}:
                    raise Failure(409, "key_conflict")
                from .lesson_meeting import legacy_fingerprint

                if prior[0] != legacy_fingerprint(name, eid, version, data):
                    raise Failure(409, "key_conflict")
            return prior[1]
    if name in {
        "masteryPresentationControl",
        "masteryPresentationObserve",
        "masteryPresentationConsent",
    }:
        from . import lesson_presentations
        from .mastery_guard import read_scope

        # Fence source permissions before the transaction commits any change.
        with connect() as db, read_scope():
            if name == "masteryPresentationControl":
                return session.receipt(
                    db,
                    actor,
                    key,
                    fingerprint,
                    lambda: lesson_presentations.control(
                        db, actor, eid, version, data, key
                    ),
                )
            if name == "masteryPresentationObserve":

                def observe_presentation():
                    lesson_presentations.observe(db, actor, eid, version, data)
                    return {
                        "resourceId": data["presentationId"],
                        "version": version,
                        "state": "confirmed",
                    }

                return session.receipt(
                    db, actor, key, fingerprint, observe_presentation
                )
            fn = lesson_presentations.consent
            return session.receipt(
                db, actor, key, fingerprint, lambda: fn(db, actor, eid, version, data)
            )
    if name == "intentPreview":
        from dataclasses import replace

        from . import authoring_jobs, intents, previews

        with connect() as db:
            owner = intents._owner(db, actor, eid)
            current = intents._version(db, eid, owner["version"])
            request = current["input"]
        work.check(owner["version"] == version and current["status"] == "ready")
        origin = request["origin"]
        source = request.get("sourceEditionId") or (
            origin.get("editionId") if origin["kind"] == "template" else None
        )
        draft = previews.prepare(
            actor, intents.preview_request(request), programs, source_edition=source
        )
        if authoring_jobs.enabled():
            draft = replace(
                draft,
                author_blocks=authoring_jobs.plan(
                    actor, draft, intent_context=intents.context(request)
                ),
            )
        else:
            raise Failure(409, "capability_missing")
        with connect() as db:
            return session.receipt(
                db,
                actor,
                key,
                fingerprint,
                lambda: intents.save_preview(db, actor, eid, version, draft, request),
            )
    if name in {
        "intentCreate",
        "intentVoiceInit",
        "intentTurn",
        "intentSelect",
        "changePropose",
        "changeDecide",
    }:
        from . import intents

        if name in {"intentCreate", "intentVoiceInit"} and not os.getenv(
            "COURSES_MASTERY_HOME"
        ):
            raise Failure(409, "capability_missing")
        if name == "intentVoiceInit":
            from . import voice_mastery

            voice_mastery._enabled()
        if name == "intentSelect":
            intents.check_preview_access(actor, data["previewId"])
        if name == "changePropose":
            with connect() as db:
                e = work.owner(db, actor, eid, write=False)
                target = data.get("targetEditionId") or e["edition_id"]
            intents.check_edition_access(actor, target)
        if name == "changeDecide" and data["decision"] in ("accept", "reconcile"):
            with connect() as db:
                work.owner(db, actor, eid, write=False)
                target = work.one(
                    db,
                    """SELECT candidate FROM learning_outcome_changes
                    WHERE id=%s AND enrollment=%s""",
                    (params["changeId"], eid),
                )["candidate"]["edition"]
            intents.check_edition_access(actor, target)
        with connect() as db:

            def apply_intent():
                if name == "intentCreate":
                    return intents.create(db, actor, data, programs)
                if name == "intentVoiceInit":
                    return intents.create_voice_draft(db, actor, data, programs)
                if name == "intentTurn":
                    from . import voice_mastery

                    voice_mastery.confirm(db, actor, "intent", eid, version, data)
                    return intents.turn(db, actor, eid, version, data, programs)
                if name == "intentSelect":
                    return intents.select(db, actor, eid, version, data)
                if name == "changePropose":
                    return intents.propose_change(db, actor, eid, version, data)
                return intents.decide_change(
                    db, actor, eid, params["changeId"], version, data
                )

            return session.receipt(db, actor, key, fingerprint, apply_intent)
    draft = None
    restart = None
    if name == "masteryRecover":
        from .mastery_guard import legacy_restart_plan, restart_plan

        restart = restart_plan(actor, eid) or legacy_restart_plan(actor, eid)
    if name == "preview":
        from dataclasses import replace

        from . import authoring_jobs, previews

        draft = previews.prepare(actor, data, programs)
        if authoring_jobs.enabled():
            draft = replace(draft, author_blocks=authoring_jobs.plan(actor, draft))
    if (
        name in {"submit", "share"}
        or name == "act"
        and data["action"] not in {"pause", "changeTeacher"}
    ):
        check_access(
            actor,
            eid,
            data.get("selection")
            if data.get("action") in {"hint", "example", "explain"}
            else None,
        )
    with connect() as db:
        resolve(db, token)
        if name == "meetingReviewRetry":
            from . import meeting_review

            return meeting_review.retry(
                db, actor, eid, params["meetingId"], version, key, data, fingerprint
            )
        if name in {"explanationReport", "explanationResolve"}:
            from . import explanation_review

            return session.receipt(db, actor, key, fingerprint, lambda: (
                explanation_review.report(db, actor, eid, version, data)
                if name == "explanationReport"
                else explanation_review.resolve(db, actor, params["reportId"], version, data)
            ))
        if name.startswith("lessonSpace"):
            from . import lesson_http

            return lesson_http.write(
                db, actor, name, params, data, version, key, fingerprint, programs
            )
        if name in {"lessonMeetingClose", "lessonMeetingResume"}:
            from . import lesson_meeting

            fn = (
                lesson_meeting.close
                if name == "lessonMeetingClose"
                else lesson_meeting.resume
            )
            return fn(db, actor, eid, version, key, data)
        if name == "lessonMeetingChangeTeacher":
            from . import lesson_meeting

            return session.receipt(db, actor, key, fingerprint, lambda: lesson_meeting.change_teacher(
                db, actor, eid, version, data
            ))
        if name == "masteryTrainingConsent":
            from . import training_consent

            return training_consent.decide(db, actor, eid, version, key, data)
        if name == "retryDraft":
            from . import authoring_jobs

            return authoring_jobs.retry(db, actor, eid, version, key, data)
        if name in {"masteryTurn", "masteryObserve", "masteryDraft", "masteryRecover"}:
            if name == "masteryRecover":
                return mastery.recover(
                    db, actor, eid, version, key, data, restart=restart
                )
            if name == "masteryTurn":
                from .lesson_http import resolver

                return mastery.turn(
                    db, actor, eid, version, key, data, resolve=resolver(programs)
                )
            if name == "masteryObserve":
                return mastery.observe(
                    db,
                    actor,
                    eid,
                    version,
                    key,
                    data,
                    variants=programs.variants() if programs else None,
                )
            fn = {
                "masteryTurn": mastery.turn,
                "masteryObserve": mastery.observe,
                "masteryDraft": mastery.draft,
                "masteryRecover": mastery.recover,
            }[name]
            return fn(db, actor, eid, version, key, data)
        if name in {"save", "submit"}:
            return work.mutate(db, actor, eid, version, key, name, data)
        return session.receipt(
            db,
            actor,
            key,
            fingerprint,
            lambda: write(db, actor, name, params, data, version, draft, programs),
        )


def mount(app):
    def handler(name, model, response):
        async def endpoint(request: Request):
            data = None
            if model:
                if request.headers.get("origin") != os.environ["COURSES_ORIGIN"]:
                    raise Failure(403, "action_denied")
                raw = bytearray()
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > 512000:
                        raise Failure(413, "invalid_input")
                try:
                    data = contracts.checked(model, json.loads(raw))
                    if name == "masteryPresentationObserve" and data["receipt"].get("selection") is None:
                        data["receipt"].pop("selection", None)
                except (ValueError, RecursionError):
                    raise Failure(422, "invalid_input") from None
            result = await run_in_threadpool(dispatch, request, name, data)
            return response.model_validate(result).model_dump(
                mode="json", by_alias=True
            )

        return endpoint

    from .explanation_contracts import ROUTES as explanation_routes
    from .intent_contracts import ROUTES as intent_routes
    from .lesson_contracts import ROUTES as lesson_routes
    from .presentation_contracts import ROUTES as presentation_routes
    from .voice_routes import ROUTES as voice_routes

    for name, (path, model, response) in (
        contracts.ROUTES
        | intent_routes
        | voice_routes
        | lesson_routes
        | presentation_routes
        | explanation_routes
    ).items():
        app.add_api_route(
            "/v2/courses" + path,
            handler(name, model, response),
            methods=["POST" if model else "GET"],
            name="learning_" + name,
        )
