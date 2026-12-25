"""Personal routes remain private. Only an editor may change the public edition."""

from copy import deepcopy
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import authoring, profiles, progress, publication, session, work
from .catalog.profiles import Ref
from .executor import gateway


def _access(db, actor):
    current = authorize(db, *actor.owner, actor.revision)
    if "learn" not in current.grants:
        require(current, "publish")
    return current


def _version(db, actor, course):
    row = db.execute(
        "SELECT version FROM learning_courses WHERE app_id=%s AND tenant_id=%s AND course=%s",
        (*actor.scope, course),
    ).fetchone()
    return row[0] if row else 0


def prepare(actor, data, programs):
    request = deepcopy(data)
    course = data["course"]
    origin = request["origin"]
    options = {}
    with connect() as db:
        actor = _access(db, actor)
        learner = "learn" in actor.grants
        seen = session.seen(db, actor) if learner else set()
        templates = programs.programs(seen=seen)
        if course not in templates:
            raise Failure()
        if origin["kind"] == "template":
            base = work.one(
                db,
                """SELECT d.manifest FROM learning_courses c
                JOIN learning_editions d ON (d.app_id,d.tenant_id,d.id)=(c.app_id,c.tenant_id,c.edition_id)
                WHERE c.app_id=%s AND c.tenant_id=%s AND c.course=%s AND d.id=%s""",
                (*actor.scope, course, origin["editionId"]),
            )["manifest"]
            # Preserve the actual published edition as the origin, even when its
            # semantic label differs from the catalog's public ID.
            templates[course] = base
            origin["editionId"] = base["edition"]
        elif origin["kind"] == "import":
            if course != "physics-9":
                raise Failure()
            options.update(
                programs.import_options(
                    corrected=origin.get("useApprovedAssessment", False)
                )
            )
        elif course == "mobile-appsec":
            options.update(
                briefs=programs.seed()["tasks"], approval=programs.BRIEF_APPROVAL
            )
        if learner:
            options.update(
                settings=profiles.load(db, actor),
                evidence=list(progress.evidence(db, actor, templates[course])),
            )
        revoked = {
            Ref(k, v)
            for k, v in db.execute(
                "SELECT method,revision FROM learning_method_blocks WHERE app_id=%s AND tenant_id=%s",
                actor.scope,
            )
        }
    with gateway(actor) as library:
        library.reviewed = programs.supports
        return authoring.prepare(
            request,
            library,
            templates=templates,
            families=programs.families(),
            capabilities={
                "appsec.v1",
                "motion.v1",
                "text",
                "graph",
                "ruler",
                "table",
                "distance-graph",
            },
            seen=seen,
            revoked=revoked,
            **options,
        )


def save(db, actor, draft, data):
    actor = _access(db, actor)
    version = _version(db, actor, draft.manifest["course"])
    key = "personal-" + uid()
    request = {"input": data}
    if data["origin"]["kind"] == "request" and "learn" in actor.grants:
        evidence = list(progress.evidence(db, actor, draft.manifest))
        pending = authoring._coverage(
            draft.manifest,
            evidence,
            datetime.now(UTC),
            authoring._route(draft.manifest["goals"]),
        )
        work.check(set(pending) == set(draft.remaining))
        request["observations"] = [e.decision.split(":")[0] for e in evidence]
        request["confirmed"] = [
            k for k in draft.manifest["criteria"] if k not in pending
        ]
    db.execute(
        """INSERT INTO learning_previews(id,app_id,tenant_id,subject_id,digest,report,manifest,compiled,request)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            key,
            *actor.owner,
            draft.fingerprint,
            Jsonb(draft.report(version)),
            Jsonb(draft.manifest),
            Jsonb(draft.plan) if draft.ready else None,
            Jsonb(request),
        ),
    )
    return {"resourceId": key, "version": version}


def _get(db, actor, draft_id):
    _access(db, actor)
    return work.one(
        db,
        """SELECT report,request,manifest,digest,compiled FROM learning_previews
        WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND id=%s""",
        (*actor.owner, draft_id),
    )


def report(db, actor, draft_id):
    return _get(db, actor, draft_id)["report"]


def check(db, actor, edition_id):
    if not edition_id.startswith("personal-"):
        return
    row = _get(db, actor, edition_id)
    m = row["manifest"]
    if not row["compiled"] or not row["report"]["publishable"]:
        raise Failure(409, "incomplete_mapping")
    request = row["request"]
    if request.get("confirmed"):
        allowed = set(request["observations"])
        proof = [
            item
            for item in progress.evidence(db, actor, m)
            if item.decision.split(":")[0] in allowed
        ]
        remaining = authoring._coverage(
            m, proof, datetime.now(UTC), authoring._route(m["goals"])
        )
        if set(remaining).intersection(request["confirmed"]):
            raise Failure(409, "incomplete_mapping")
    seen = session.seen(db, actor)
    for key, step in m["steps"].items():
        session.policy(db, actor, step)
        if step["mode"] != "training" and row["compiled"][key]["family"] in seen:
            raise Failure(409, "incomplete_mapping")


def publish(actor, data, version, key, programs):
    fingerprint = digest(["publish", data, version])
    with connect() as db:
        require(authorize(db, *actor.owner, actor.revision), "publish")
        previous = db.execute(
            "SELECT fingerprint,receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
            (*actor.owner, key),
        ).fetchone()
        if previous:
            if previous[0] != fingerprint:
                raise Failure(409, "key_conflict")
            return previous[1]
        source = _get(db, actor, data["draftId"])
        work.check(
            source["digest"] == data["digest"]
            and source["report"]["version"] == version
        )
        if not source["request"] or not source["report"]["publishable"]:
            raise Failure(409, "incomplete_mapping")
        request = source["request"]["input"]
        if source["request"].get("observations"):
            raise Failure(403, "action_denied")
    draft = prepare(actor, request, programs)
    with connect() as db:
        require(authorize(db, *actor.owner, actor.revision), "publish")

        def apply():
            eid = publication.publish(
                db, actor, draft, expected=version, fingerprint=data["digest"]
            )
            return {
                "resourceId": eid,
                "version": _version(db, actor, draft.manifest["course"]),
            }

        return session.receipt(db, actor, key, fingerprint, apply)
