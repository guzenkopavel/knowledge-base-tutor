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
from . import contracts, profiles, progress, release, session, views, voice, work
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
    params = request.path_params
    eid = params.get("id")
    token = request.cookies.get(COOKIE, "")
    writable = release.writable()
    programs = getattr(request.app.state, "learning", None)
    with connect() as db:
        actor = resolve(db, token)
        release.pilot(request, actor)
        if name == "records":
            from . import reviews

            return reviews.records(db, actor)
        if "review" in actor.grants and name == "operation":
            return work.lookup(db, actor, params["key"])
        editor = "publish" in actor.grants and "learn" not in actor.grants
        if not (
            editor
            and name
            in {"capabilities", "catalog", "preview", "draftReport", "operation"}
        ):
            require(
                actor, {"publish": "publish", "review": "review"}.get(name, "learn")
            )
        if name == "preferences":
            return profiles.load(db, actor)
        if name == "shelf":
            return views.shelf(db, actor)
        if name == "plan":
            from . import plan

            return plan.report(db, actor, programs)
        if name == "voiceDraft":
            return voice.draft(db, actor, eid)
        if name == "capabilities":
            return dict(
                schemaVersion="2",
                subjects=["motion.v1", "appsec.v1"],
                features=["text", "graph", "ruler", "table"]
                + [k for k in ("publish", "enroll") if release.enabled(k)],
                writable=writable,
            )
        if name == "catalog":
            catalog = views.catalog(db, actor, request.app.state.teacher_names)
            if not release.enabled("publish" if editor else "enroll"):
                catalog["courses"] = []
            if editor:
                catalog["teachers"] = []
            return catalog
        if name == "progress":
            return progress.report(db, actor)
        if name == "operation":
            return work.lookup(db, actor, params["key"])
        if name == "draftReport":
            from . import previews

            return previews.report(db, actor, eid)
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
    if not writable:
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
    if name == "voiceCall":
        check_access(actor, eid)
        return voice.issue(token, eid, version, key, data)
    if name == "publish":
        from . import previews

        return previews.publish(actor, data, version, key, programs)
    fingerprint = digest(
        [eid, version, name, data]
        if name in {"save", "submit"}
        else [name, params, data, version]
    )
    with connect() as db:
        prior = db.execute(
            "SELECT fingerprint,receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
            (*actor.owner, key),
        ).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise Failure(409, "key_conflict")
            return prior[1]
    draft = None
    if name == "preview":
        from . import previews

        draft = previews.prepare(actor, data, programs)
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
                except (ValueError, RecursionError):
                    raise Failure(422, "invalid_input") from None
            result = await run_in_threadpool(dispatch, request, name, data)
            return response.model_validate(result).model_dump(mode="json")

        return endpoint

    for name, (path, model, response) in contracts.ROUTES.items():
        app.add_api_route(
            "/v2/courses" + path,
            handler(name, model, response),
            methods=["POST" if model else "GET"],
            name="learning_" + name,
        )
