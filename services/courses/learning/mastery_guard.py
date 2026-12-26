"""Scoped Library grants and durable model reservations for private lessons."""

import hashlib
import logging
import os
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace

from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..engine.deeptutor.guard import GuardDenied, LessonGuard, SourceFragment
from ..http.auth import authorize, require
from ..storage import connect, digest
from . import publication, release, work
from .executor import gateway
from .library import request_for

log = logging.getLogger(__name__)
_read_checks = ContextVar("mastery_read_checks", default=None)
_read_fences = ContextVar("mastery_read_fences", default=None)


@contextmanager
def read_scope():
    """Deduplicate Library checks within one read and fence the response."""
    checks = {}
    token = _read_checks.set(checks)
    fence_token = _read_fences.set([])
    try:
        yield
        # Recheck the complete set immediately before returning any projection.
        for actor, placements in checks.values():
            with connect() as db:
                require(authorize(db, *actor.owner, actor.revision), "learn")
            _check_placements_uncached(actor, placements)
        for verify in _read_fences.get():
            verify()
    except (GuardDenied, LibraryFailure) as exc:
        raise Failure(409, "paused") from exc
    finally:
        _read_fences.reset(fence_token)
        _read_checks.reset(token)


def watch_binding(actor, enrollment):
    """Reject a projection assembled across different versions of a lesson."""
    def fingerprint():
        with connect() as db:
            require(authorize(db, *actor.owner, actor.revision), "learn")
            e = work.owner(db, actor, enrollment, write=False)
            b = work.one(db, """SELECT * FROM learning_mastery_bindings
                WHERE enrollment=%s AND generation=%s""", (enrollment, e["generation"]))
            return digest([e["id"], e["version"], e["stage"], e["frozen"], e["state"], b["id"],
                           b["generation"], b["action_version"], b["status"],
                           b["public_state"], b["snapshot"]])

    expected = fingerprint()

    def verify():
        if fingerprint() != expected:
            raise Failure(409, "version_conflict")

    fences = _read_fences.get()
    if fences is None:
        raise RuntimeError("mastery read scope required")
    fences.append(verify)

STUDY_TOOLS = frozenset({
    "mastery_quiz", "mastery_grade", "mastery_assess", "mastery_status",
    "mastery_skip_question", "ask_user",
})


def _hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _actor(db, binding):
    row = work.one(db, """SELECT e.*,b.account_revision FROM learning_enrollments e
      JOIN learning_mastery_bindings b ON b.enrollment=e.id WHERE b.id=%s
      AND b.generation=e.generation AND e.executor='deeptutor' AND NOT e.frozen""", (binding,))
    actor = authorize(db, row["app_id"], row["tenant_id"], row["subject_id"], row["account_revision"])
    require(actor, "learn")
    return actor, row


def _read(lib, placement):
    if not lib.inspect({"source": placement})["source"]:
        raise GuardDenied("source_unavailable")
    # Teaching permission does not imply permission to send text to a model.
    request = {**request_for(placement), "purpose": "model"}
    item = lib.client.call("read", request)
    if item.get("kind") != "text" or item.get("nextOffset") is not None or not item.get("text"):
        raise GuardDenied("source_not_complete_text")
    return item["text"]


def _collect(actor, manifest):
    grants = []
    seen = {}
    with gateway(actor) as lib:
        for p in manifest["placements"].values():
            if p["purpose"] != "teach" or p["format"] != "text" or p["assists"] or p["role"] not in {
                "demonstrate", "example", "practice"
            }:
                continue
            role = "practice" if p["role"] == "practice" else "explain"
            key = digest([p["resource"], p["knowledge"], p["goal"], p["role"]])
            if key in seen:
                if p["goal"] not in seen[key]["goals"]:
                    seen[key]["goals"].append(p["goal"])
                continue
            # Unlicensed optional material never enters the model context.
            try:
                text = _read(lib, p)
            except GuardDenied:
                continue
            except LibraryFailure as exc:
                if exc.status in {401, 403, 404}:
                    continue
                raise
            ref = p["resource"]
            grant = {
                "placement": p, "collection_id": ref["collectionId"], "object_id": ref["objectId"],
                "revision": str(ref["revision"]),
                # A permission covers this particular teaching relationship.
                # The same text used for another goal remains a distinct grant.
                "fragment_id": ref.get("fragmentId", "whole") + ":" + key[:16],
                "role": role,
                "text": text, "sha256": _hash(text), "goals": [p["goal"]],
            }
            grants.append(grant)
            seen[key] = grant
    if not grants or sum(len(g["text"].encode()) for g in grants) > 128_000:
        raise GuardDenied("source_set_unavailable")
    return grants


def _fragments(grants):
    fields = {"collection_id", "object_id", "revision", "fragment_id", "role", "text", "sha256"}
    return tuple(SourceFragment(**{"text": "", **{k: v for k, v in g.items() if k in fields}}) for g in grants)


def authored_goals(grants, expected, digests):
    """A derived proposal belongs to its complete, originally approved source set."""
    originals = [(g, s) for g, s in zip(grants, _fragments(grants)) if not g.get("derived_goal")]
    return {goal for goal, keys in expected.items()
            if keys and {replace(s, role="author").key for g, s in originals if goal in g["goals"]} == set(keys)
            and all(digests.get(replace(s, role="author").key) == g["sha256"]
                    for g, s in originals if goal in g["goals"])}


def reconcile_bindings(grants, topic):
    """Reuse an old fragment identity only for the same authorized relationship."""
    pinned = topic.get("source_bindings", [])
    result = []
    for grant in grants:
        matches = [p for p in pinned if p["placement"] == grant["placement"]
                   and p["role"] == grant["role"] and p["sha256"] == grant["sha256"]
                   and p["goals"] == grant["goals"]]
        if len(matches) > 1:
            raise GuardDenied("ambiguous_source_binding")
        result.append({**grant, "fragment_id": matches[0]["fragment_id"]} if matches else grant)
    keys = [s.key for s in _fragments(result)]
    if len(keys) != len(set(keys)):
        raise GuardDenied("ambiguous_source_binding")
    return result


def eligible_goals(grants, topic):
    available = {goal for g in grants for goal in g["goals"]}
    if topic.get("authored_sources"):
        available &= authored_goals(grants, topic["authored_sources"], topic.get("authored_digests", {}))
    objectives = topic["objectives"]
    while True:
        reduced = {o["id"] for o in objectives if o["id"] in available
                   and set(o.get("prerequisite_ids", [])) <= available}
        if reduced == available:
            return reduced
        available = reduced


def _lease(db, binding, command, lease):
    return db.execute("""SELECT 1 FROM learning_mastery_commands WHERE binding=%s AND id=%s
        AND lease=%s AND expires>clock_timestamp() AND status IN ('sent','unknown')""",
        (binding, command, lease)).fetchone() is not None


def _guard(binding, command, lease, root, scope, generation, grants, selected, retained, tool_placements,
           lesson_tools=False):
    def tool_options():
        """Describe reviewed tools for the current licensed teaching sources only."""
        from . import tool_catalog as catalog
        from .tool_sources import REVIEWED, reference

        with connect() as db:
            actor, _row = _actor(db, binding)
            if not _lease(db, binding, command, lease):
                raise GuardDenied("lease_lost")
        options = {}
        caps = frozenset({"manual-frames", "numeric-position", "static-plot", "input.interval",
                          "input.event", "case.view", "input.text"})
        context = catalog.Context(scope, binding, generation, "current", "current", "current", "training",
                                  caps, frozenset(catalog.TOOLS))
        with gateway(actor) as lib:
            for p in tool_placements:
                r = p["resource"]
                key = (r["collectionId"], r["objectId"], r["revision"])
                if key not in REVIEWED or p["purpose"] != "teach" or p["assists"]:
                    continue
                checksum, data = REVIEWED[key]
                if _hash(_read(lib, p)) != checksum:
                    raise GuardDenied("source_changed")
                kind = data["kind"]
                actions = sorted({action for tool in catalog.TOOLS.values() for action in tool.actions
                                  if catalog.search(action, kind, context)})
                ref = reference(r)
                options[ref["id"]] = {"source": ref, "kind": kind,
                    "units": ["s", "m"] if kind == "motion.linear" else ["local-clock"],
                    "actions": actions, "limits": {"maxPoints": 100} if kind == "motion.linear" else {"maxEvents": 100}}
        with connect() as db:
            _actor(db, binding)
            if not _lease(db, binding, command, lease):
                raise GuardDenied("lease_lost")
        return list(options.values())

    def authorize_stage(ident, stage, guard):
        if ident != binding:
            return False
        if stage == "model" and not guard.selected:
            return False
        # Check the lease and current account before and after Library calls.
        with connect() as db:
            actor, row = _actor(db, binding)
            record = db.execute("""SELECT g.identity,b.provider FROM learning_mastery_guards g
                JOIN learning_mastery_bindings b ON b.id=g.binding WHERE g.binding=%s""",
                (binding,)).fetchone()
            if (record and record[1] == "deeptutor" and not release.deeptutor_live()
                    and stage in {"model", "create", "turn", "tool_execute"}):
                return False
            if not _lease(db, binding, command, lease) or not record or record[0] != guard.identity() or actor.owner != guard.scope or row["generation"] != guard.generation:
                return False
            if stage in {"assessment_guidance", "model", "model_delivery", "tool_execute", "delivery"}:
                payload = db.execute(
                    "SELECT payload FROM learning_mastery_commands WHERE id=%s AND binding=%s",
                    (command, binding),
                ).fetchone()
                expected = (payload[0] if payload else {}).get("assessment_guidance")
                if stage in {"model", "model_delivery", "tool_execute", "delivery"} and row["state"].get("teacherContext"):
                    from . import lesson_meeting

                    if (not payload or not payload[0].get("teacherScope")
                            or lesson_meeting.teacher_scope(db, actor, row) != payload[0]["teacherScope"]):
                        return False
                if expected:
                    from . import meeting_review

                    if row["state"].get("attempt") or row["state"].get("changeBoundary") or (
                        meeting_review.guidance(db, actor, row["id"]) != expected
                    ):
                        return False
        active = {s.key for s in guard.active_sources}
        fragments = _fragments(grants)
        _check_grants(actor, [g for g, s in zip(grants, fragments) if s.key in active])
        with connect() as db:
            current_actor, current_row = _actor(db, binding)
            if not _lease(db, binding, command, lease):
                return False
            if stage in {"model", "model_delivery", "tool_execute", "delivery"} and current_row["state"].get("teacherContext"):
                from . import lesson_meeting

                payload = db.execute("SELECT payload FROM learning_mastery_commands WHERE id=%s AND binding=%s",
                                     (command, binding)).fetchone()
                if (not payload or not payload[0].get("teacherScope")
                        or lesson_meeting.teacher_scope(db, current_actor, current_row) != payload[0]["teacherScope"]):
                    return False
            if stage == "model":
                # Record before dispatch, even if the provider outcome is lost.
                for key in guard.selected:
                    db.execute("INSERT INTO learning_mastery_exposures VALUES(%s,%s) ON CONFLICT DO NOTHING",
                               (binding, key))
        return True

    def reserve(ident, request, amount):
        if ident != binding:
            return False
        with connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,71))", (binding,))
            _actor(db, binding)
            if not _lease(db, binding, command, lease):
                return False
            turn = db.execute("""SELECT t.token_limit FROM learning_mastery_turns t
              JOIN learning_mastery_commands c ON c.root_turn=t.id
              WHERE t.id=%s AND t.binding=%s AND c.id=%s AND c.binding=%s""",
              (root, binding, command, binding)).fetchone()
            if not turn:
                return False
            limit = turn[0]
            reserved, used, unresolved = db.execute(
                """SELECT coalesce(sum(reserved) FILTER (WHERE used IS NULL),0),
                coalesce(sum(used),0),count(*) FILTER (WHERE used IS NULL)
                FROM learning_mastery_spend WHERE binding=%s AND (root_turn=%s OR root_turn IS NULL)""",
                (binding, root),
            ).fetchone()
            if unresolved:
                raise GuardDenied("budget_pending")
            if reserved + used + amount > limit:
                return False
            db.execute("""INSERT INTO learning_mastery_spend(binding,request,reserved,root_turn,command)
                       VALUES(%s,%s,%s,%s,%s)""", (binding, request, amount, root, command))
        return True

    def settle(ident, request, usage):
        if ident != binding:
            raise GuardDenied("budget_scope")
        total = (usage or {}).get("total_tokens")
        if type(total) is not int or total < 0:
            return  # An unknown charge retains the reservation.
        with connect() as db:
            row = db.execute(
                """UPDATE learning_mastery_spend SET used=%s
                WHERE binding=%s AND request=%s AND used IS NULL AND reserved>=%s RETURNING request""",
                (total, binding, request, total),
            ).fetchone()
            if not row:
                prior = db.execute("SELECT used FROM learning_mastery_spend WHERE binding=%s AND request=%s",
                                   (binding, request)).fetchone()
                if not prior or prior[0] != total:
                    raise GuardDenied("invalid_usage")

    def lesson_callback(ident, operation, args):
        from . import lesson_presentations

        if ident != binding:
            raise GuardDenied("lesson_scope")
        return lesson_presentations.native(binding, command, lease, operation, args)

    return LessonGuard(scope=scope, generation=generation, sources=_fragments(grants),
                       tools=STUDY_TOOLS, purpose="study", max_output_tokens=1024,
                       grade_max_output_tokens=2048,
                       max_input_bytes=1_000_000, authorize=authorize_stage, reserve=reserve, settle=settle,
                       selected=tuple(selected), retained=tuple(retained), tool_options=tool_options,
                       lesson_tools=lesson_callback if lesson_tools else None)


def _check_grants(actor, grants):
    placements = {}
    for g in grants:
        for p in g.get("origins", [g["placement"]]):
            placements[digest(p)] = p
    _check_placements(actor, placements)


def _check_placements(actor, placements):
    """Deduplicate identical checks only within the current fenced request."""
    checks = _read_checks.get()
    if checks is None:
        return _check_placements_uncached(actor, placements)
    key = (*actor.owner, actor.revision)
    if key not in checks:
        checks[key] = (actor, {})
    known = checks[key][1]
    pending = {digest(p): p for p in placements.values() if digest(p) not in known}
    if pending:
        _check_placements_uncached(actor, pending)
        known.update(pending)


def _check_placements_uncached(actor, placements):
    if not placements:
        return
    with gateway(actor) as lib:
        if not all(lib.inspect(placements).values()):
            raise GuardDenied("source_unavailable")
        groups = {}
        for p in placements.values():
            groups.setdefault((p["role"], p["format"]), []).append(p["resource"])
        for (role, fmt), refs in groups.items():
            for i in range(0, len(refs), 100):
                reply = lib.client.call("resolve", {"refs": refs[i:i + 100], "role": role,
                                        "format": fmt, "purpose": "model"})
                if len(reply["items"]) != len(refs[i:i + 100]) or any(
                        item["status"] != "available" for item in reply["items"]):
                    raise GuardDenied("model_source_unavailable")


def _exposed_lessons(db, binding):
    """Return pinned structured placements actually sent to the model."""
    rows = db.execute(
        """SELECT DISTINCT c.payload->'lesson_grant'->'example'->'sourcePlacement'
        FROM learning_mastery_commands c JOIN learning_mastery_exposures x
          ON x.binding=c.binding
         AND x.fragment=c.payload->'lesson_grant'->'example'->>'sourceKey'
        WHERE c.binding=%s AND c.payload->>'purpose'='example_task'""",
        (binding,),
    ).fetchall()
    return {digest(p): p for (p,) in rows if p}


def visible(actor, enrollment):
    """A revoked source also revokes all generated material in this generation."""
    try:
        with connect() as db:
            from . import mastery
            _e, binding = mastery.binding(db, actor, enrollment)
            row = db.execute("SELECT grants,scoped FROM learning_mastery_guards WHERE binding=%s",
                             (binding["id"],)).fetchone()
            if not row:
                return not binding["snapshot"] and not binding["public_state"]
            exposed = {r[0] for r in db.execute("SELECT fragment FROM learning_mastery_exposures WHERE binding=%s",
                                               (binding["id"],))}
            lessons = _exposed_lessons(db, binding["id"])
        grants = row[0]
        if row[1]:
            grants = [g for g, s in zip(grants, _fragments(grants)) if s.key in exposed]
        placements = dict(lessons)
        for grant in grants:
            for placement in grant.get("origins", [grant["placement"]]):
                placements[digest(placement)] = placement
        _check_placements(actor, placements)
        with connect() as db:
            _actor(db, binding["id"])
        return True
    except Exception:
        log.exception("Cannot establish mastery visibility")
        return False


def history_visible(actor, binding):
    """Reauthorize a historical generation without granting it execution rights."""
    try:
        with connect() as db:
            row = db.execute("""SELECT g.grants,g.scoped FROM learning_mastery_bindings b
                JOIN learning_enrollments e ON e.id=b.enrollment
                JOIN learning_mastery_guards g ON g.binding=b.id
                WHERE b.id=%s AND (e.app_id,e.tenant_id,e.subject_id)=(%s,%s,%s)""",
                (binding, *actor.owner)).fetchone()
            if not row:
                return False
            grants, scoped = row
            if scoped:
                exposed = {r[0] for r in db.execute(
                    "SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (binding,))}
                grants = [g for g, s in zip(grants, _fragments(grants)) if s.key in exposed]
            lessons = _exposed_lessons(db, binding)
        placements = dict(lessons)
        for grant in grants:
            for placement in grant.get("origins", [grant["placement"]]):
                placements[digest(placement)] = placement
        _check_placements(actor, placements)
        return True
    except Exception:
        log.exception("Cannot establish historical mastery visibility")
        return False


def read_guard(actor, binding):
    """Reauthorize a pinned generation for a read-only native schedule snapshot."""
    with connect() as db:
        current, enrollment = _actor(db, binding)
        if current.owner != actor.owner or current.revision != actor.revision:
            raise GuardDenied("lesson_scope")
        row = db.execute(
            "SELECT grants,identity,lesson_tools FROM learning_mastery_guards WHERE binding=%s",
            (binding,),
        ).fetchone()
        if not row:
            raise GuardDenied("lesson_guard_required")
        grants, identity, tools = row
        exposed = {r[0] for r in db.execute(
            "SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (binding,)
        )}
        topic = db.execute(
            "SELECT topic FROM learning_mastery_bindings WHERE id=%s", (binding,)
        ).fetchone()[0]
    fragments = _fragments([{**g, "text": ""} for g in grants])
    with gateway(actor) as lib:
        for g, fragment in zip(grants, fragments, strict=True):
            if fragment.key not in exposed:
                continue
            text = (topic.get("proposals", {}).get(g["derived_goal"], "")
                    if g.get("derived_goal") else _read(lib, g["placement"]))
            if _hash(text) != g["sha256"]:
                raise GuardDenied("source_changed")
            g["text"] = text
    def authorize_read(ident, stage, guard):
        if ident != binding or stage not in {"binding", "path_read", "delivery"}:
            return False
        with connect() as db:
            current, _row = _actor(db, binding)
            saved = db.execute(
                "SELECT identity FROM learning_mastery_guards WHERE binding=%s", (binding,)
            ).fetchone()
            if not saved or saved[0] != identity or guard.identity() != identity:
                return False
        active = {s.key for s in guard.active_sources}
        _check_grants(current, [g for g, s in zip(grants, _fragments(grants), strict=True)
                                if s.key in active])
        return True
    def denied(*_args):
        raise GuardDenied("read_only")
    limit = int(os.getenv("COURSES_MASTERY_TOKEN_LIMIT", "250000"))
    guard = LessonGuard(scope=actor.owner, generation=enrollment["generation"],
        sources=_fragments(grants), tools=STUDY_TOOLS, purpose="study",
        max_output_tokens=1024, max_input_bytes=1_000_000, authorize=authorize_read,
        reserve=denied, settle=denied, retained=tuple(exposed),
        lesson_tools=denied if tools else None)
    if guard.identity() != identity or limit <= 0:
        raise GuardDenied("guard_conflict")
    return guard


def restart_plan(actor, enrollment):
    """Only a confirmed revoked exposure authorizes a clean generation."""
    from . import mastery
    with connect() as db:
        e, b = mastery.binding(db, actor, enrollment)
        row = db.execute("SELECT grants,scoped FROM learning_mastery_guards WHERE binding=%s",
                         (b["id"],)).fetchone()
        if not row:
            return None
        exposed = {r[0] for r in db.execute("SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (b["id"],))}
        manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    grants = row[0]
    if row[1]:
        grants = [g for g, s in zip(grants, _fragments(grants)) if s.key in exposed]
    for grant in grants:
        try:
            _check_grants(actor, [grant])
        except GuardDenied:
            # A clean generation must have at least one currently licensed source.
            try:
                current = reconcile_bindings(_collect(actor, manifest), b["topic"])
            except GuardDenied:
                return None
            return b["id"] if eligible_goals(current, b["topic"]) else None
    return None


def legacy_restart_plan(actor, enrollment):
    """Offer a clean generation for an unbound legacy map, never infer its IDs."""
    from . import mastery

    with connect() as db:
        e, b = mastery.binding(db, actor, enrollment)
        state = (b["snapshot"] or {}).get("state") or {}
        modules = state.get("map") or []
        if (not modules or any(m.get("client_ref") for m in modules)
            or mastery.valid_map(b["topic"], state)
            or db.execute("""SELECT 1 FROM learning_mastery_commands WHERE binding=%s
                AND status IN ('queued','sent','unknown')""", (b["id"],)).fetchone()):
            return None
        manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    # Old topics may lack objective IDs altogether. Reconstruct only the new
    # generation from the authoritative edition, without mapping old points.
    topic = {**b["topic"], "objectives": [
        {"id": key, "prerequisite_ids": goal["prerequisites"]}
        for key, goal in manifest["goals"].items()]}
    try:
        grants = reconcile_bindings(_collect(actor, manifest), topic)
    except GuardDenied:
        return None
    reading = ((topic.get("learner_context") or {}).get("languages") or {}).get("reading")
    if reading is not None:
        grants = [g for g in grants if g["placement"]["language"] in reading]
    if eligible_goals(grants, topic) != set(manifest["goals"]):
        return None
    return b["id"]


def for_binding(binding, command, lease):
    with connect() as db:
        actor, row = _actor(db, binding)
        if not _lease(db, binding, command, lease):
            raise GuardDenied("lease_lost")
        old = db.execute("SELECT grants,identity,scoped,lesson_tools FROM learning_mastery_guards WHERE binding=%s", (binding,)).fetchone()
        root = db.execute("SELECT root_turn FROM learning_mastery_commands WHERE id=%s AND binding=%s",
                          (command, binding)).fetchone()[0]
        manifest = publication.edition(db, actor, row["edition_id"])["manifest"]
        state = db.execute("SELECT snapshot FROM learning_mastery_bindings WHERE id=%s", (binding,)).fetchone()[0]
        kind = db.execute("SELECT kind FROM learning_mastery_commands WHERE id=%s", (command,)).fetchone()[0]
        topic = db.execute("SELECT topic FROM learning_mastery_bindings WHERE id=%s", (binding,)).fetchone()[0]
        exposed = {r[0] for r in db.execute("SELECT fragment FROM learning_mastery_exposures WHERE binding=%s", (binding,))}
    stored = old[0] if old else None
    grants = (reconcile_bindings(_collect(actor, manifest), topic) if stored is None
              else [{**g, "text": ""} for g in stored])
    if stored is None:
        authored = topic.get("authored_sources", {})
        if authored:
            allowed_goals = authored_goals(grants, authored, topic.get("authored_digests", {}))
            # A proposal depends on the complete original source set.
            grants = [g for g in grants if set(g["goals"]) <= allowed_goals]
            topic["proposals"] = {k: v for k, v in topic["proposals"].items() if k in allowed_goals}
        # A proposal is derived from the exact licensed support of this goal.
        # Its text is delivered only in that goal's context.
        for goal, proposal in topic.get("proposals", {}).items():
            base = next((g for g in grants if goal in g["goals"]), None)
            if base:
                grants.append({**base, "fragment_id": "proposal-" + goal,
                               "role": "explain", "text": proposal, "sha256": _hash(proposal),
                               "goals": [goal], "derived_goal": goal,
                               "origins": [g["placement"] for g in grants if goal in g["goals"]]})
    elif any(g.get("derived_goal") for g in grants):
        allowed = authored_goals(grants, topic.get("authored_sources", {}), topic.get("authored_digests", {}))
        if any(g.get("derived_goal") and g["derived_goal"] not in allowed for g in grants):
            raise GuardDenied("derived_sources_changed")
    if stored is None:
        reading = ((topic.get("learner_context") or {}).get("languages") or {}).get("reading")
        if reading is not None:
            grants = [g for g in grants if g["placement"]["language"] in reading]
    if kind == "create" and stored is None:
        # A revoked source must not prevent an independent, licensed goal
        # from starting in a clean generation.
        available = eligible_goals(grants, topic)
        objectives = topic["objectives"]
        if not available:
            raise GuardDenied("objective_source_unavailable")
        if row["generation"] == 1 and available != {o["id"] for o in objectives}:
            raise GuardDenied("objective_source_unavailable")
        topic["blocked_objectives"] = [
            {"id": o["id"], "title": o["title"], "reason": "Нет разрешённой опоры или предпосылки."}
            for o in objectives if o["id"] not in available]
        topic["objectives"] = [o for o in objectives if o["id"] in available]
        grants = [g for g in grants if set(g["goals"]) & available]
    state = (state or {}).get("state", {})
    module = next((m for m in state.get("map", []) if m["id"] == state.get("active_module_id")), None)
    goal = module.get("client_ref") if module else None
    if goal not in manifest["goals"]:
        goal = None
    if not state.get("map") or not exposed and not module:
        goal = topic["objectives"][0]["id"]
    selected = [s.key for g, s in zip(grants, _fragments(grants))
                if kind == "create" or goal and goal in g.get("goals", [g["placement"]["goal"]])]
    if old and not old[2]:
        exposed = {s.key for s in _fragments(grants)}
    if stored is not None:
        active = set(selected) | exposed
        with gateway(actor) as lib:
            for g, fragment in zip(grants, _fragments(grants)):
                if fragment.key not in active:
                    continue
                if g.get("derived_goal"):
                    # Recheck the originating source before using its proposal.
                    _read(lib, g["placement"])
                    text = topic.get("proposals", {}).get(g["derived_goal"], "")
                else:
                    text = _read(lib, g["placement"])
                if _hash(text) != g["sha256"]:
                    raise GuardDenied("source_changed")
                g["text"] = text
    # Structured exercises may be licensed for teaching while excluded from
    # text fragments. Only their reviewed metadata is eligible here.
    tool_placements = [p for p in manifest["placements"].values()
        if p["goal"] == goal and p["purpose"] == "teach" and not p["assists"]
        and p["role"] in {"demonstrate", "example", "practice"}]
    enable_lesson_tools = old[3] if old else os.getenv("COURSES_LESSON_TOOLS") == "1"
    guard = _guard(binding, command, lease, root, actor.owner, row["generation"], grants, selected, exposed,
                   tool_placements, enable_lesson_tools)
    if not old:
        limit = int(os.getenv("COURSES_MASTERY_TOKEN_LIMIT", "250000"))
        if limit <= 0:
            raise GuardDenied("invalid_budget")
        with connect() as db:
            _actor(db, binding)
            if not _lease(db, binding, command, lease):
                raise GuardDenied("lease_lost")
            refs = [{k: v for k, v in g.items() if k != "text"} for g in grants]
            db.execute("""INSERT INTO learning_mastery_guards(binding,identity,grants,token_limit,scoped,lesson_tools)
              VALUES(%s,%s,%s,%s,true,%s) ON CONFLICT DO NOTHING""",
              (binding, guard.identity(), Jsonb(refs), limit, enable_lesson_tools))
            identity = db.execute("SELECT identity FROM learning_mastery_guards WHERE binding=%s", (binding,)).fetchone()[0]
            if identity != guard.identity():
                raise GuardDenied("guard_conflict")
    elif old[1] != guard.identity():
        raise GuardDenied("guard_conflict")
    if kind == "create":
        with connect() as db:
            _actor(db, binding)
            if not _lease(db, binding, command, lease):
                raise GuardDenied("lease_lost")
            for objective in topic["objectives"]:
                objective["source_refs"] = [s.key for g, s in zip(grants, _fragments(grants))
                    if not g.get("derived_goal") and objective["id"] in g.get("goals", [g["placement"]["goal"]])]
                if not objective["source_refs"]:
                    raise GuardDenied("objective_source_unavailable")
            db.execute("UPDATE learning_mastery_bindings SET topic=%s WHERE id=%s", (Jsonb(topic), binding))
    return guard
