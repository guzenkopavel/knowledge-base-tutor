"""Stage a reorder in a private authoring workspace before asking for consent.

Only the isolated workspace is mutated. Sent native commands are reconciled
by their original identifiers, including after a worker loses its lease.
"""
import logging
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from psycopg.types.json import Jsonb

from services.knowledge_library.auth import Failure as LibraryFailure

from ..contracts import Failure
from ..engine.deeptutor.guard import GuardDenied, LessonGuard, SourceFragment
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import authoring_jobs, mastery_guard, release, work

log = logging.getLogger(__name__)


def _id(change, purpose):
    return str(uuid5(NAMESPACE_URL, digest(["personal-revision", change, purpose])))


def _actor(db, change):
    row = work.one(db, """SELECT e.*,a.revision FROM learning_enrollments e
        JOIN accounts a ON (a.app_id,a.tenant_id,a.subject_id)=(e.app_id,e.tenant_id,e.subject_id)
        WHERE e.id=%s""", (change["enrollment"],))
    actor = authorize(db, row["app_id"], row["tenant_id"], row["subject_id"], row["revision"])
    require(actor, "learn")
    work.check(not row["frozen"] and row["generation"] == change["generation"]
               and row["edition_id"] == change["base_edition"])
    return actor


def _lease(db, change):
    return bool(db.execute("""SELECT 1 FROM learning_outcome_changes
        WHERE id=%s AND lease=%s AND expires>clock_timestamp()
        AND status IN ('preparing','accepted')""", (change["id"], change["lease"])).fetchone())


def _workspace(change, actor):
    from ..engine.deeptutor.mastery import MasteryAdapter

    revision = change["revision"]
    grants = authoring_jobs._load_grants(actor, revision["grants"])
    fragments = tuple({s.key: s for s in (
        SourceFragment(**{k: g[k] for k in ("collection_id", "object_id", "revision",
                                           "fragment_id", "text", "sha256")}, role="author")
        for g in grants)}.values())
    binding = _id(change["id"], "workspace")

    def auth(ident, stage, guard):
        if ident != binding:
            return False
        with connect() as db:
            current = _actor(db, change)
            if current.owner != actor.owner or current.revision != actor.revision or not _lease(db, change):
                return False
        mastery_guard._check_grants(current, grants)
        with connect() as db:
            return _lease(db, change)

    guard = LessonGuard(scope=actor.owner, generation=change["id"], sources=fragments,
        selected=tuple(s.key for s in fragments), tools=frozenset({"mastery_build", "mastery_revise"}),
        purpose="authoring", max_output_tokens=1024, max_input_bytes=1_000_000,
        authorize=auth, reserve=lambda *_: False, settle=lambda *_: None)
    return MasteryAdapter(Path(os.environ["COURSES_MASTERY_HOME"]), guard=guard), binding


def _plan(change, actor):
    candidate = change["candidate"]
    manifest, outline = candidate["manifest"], candidate["outline"]
    grants = mastery_guard.reconcile_bindings(mastery_guard._collect(actor, manifest), outline)
    authored = {o["id"]: o.get("source_refs", []) for o in outline["objectives"]}
    if not outline.get("static_outline") and any(authored.values()):
        allowed = mastery_guard.authored_goals(grants, authored, outline.get("source_digests", {}))
        work.check(allowed == set(manifest["goals"]))
    entry = next((manifest["placements"][p]["goal"]
        for p in manifest["steps"][manifest["entry"]]["placements"] if p in manifest["placements"]), None)
    objectives = []
    for key, goal in manifest["goals"].items():
        selected = [g for g in grants if key in g["goals"]]
        work.check(selected)
        objectives.append({"id": key, "title": goal["title"],
            "description": ". ".join(manifest["criteria"][c]["action"] for c in goal["criteria"]),
            "prerequisite_ids": goal["prerequisites"], "required_visual_tasks": authoring_jobs.visuals(manifest, key),
            "source_refs": authoring_jobs.author_refs(selected)})
    priority = set(outline.get("personal_order") or [])
    if outline.get("personal_order"):
        by_id = {o["id"]: o for o in objectives}
        objectives = [by_id[k] for k in outline["personal_order"]]
    else:
        objectives = authoring_jobs.order(objectives, priority or {entry})
    topic = {"title": manifest["title"], "description": manifest["title"], "objectives": objectives,
             "teaching_language": ((outline.get("learner_context") or {}).get("languages") or {}).get("explanation", "ru")}
    return {"topic": topic, "grants": [{k: v for k, v in g.items() if k != "text"} for g in grants]}


def _save(change, phase, revision, status=None, *, fingerprint=None, delay=False):
    with connect() as db:
        if not _lease(db, change):
            return
        db.execute("""UPDATE learning_outcome_changes SET revision_phase=%s,revision=%s,
            status=coalesce(%s,status),digest=coalesce(%s,digest),lease=NULL,
            expires=CASE WHEN %s THEN now()+interval '30 seconds' ELSE NULL END
            WHERE id=%s AND lease=%s""", (phase, Jsonb(revision), status, fingerprint, delay, change["id"], change["lease"]))


def _sent(change, phase):
    with connect() as db:
        work.check(_lease(db, change))
        db.execute("UPDATE learning_outcome_changes SET revision_phase=%s WHERE id=%s AND lease=%s",
                   (phase, change["id"], change["lease"]))


def tick():
    if not release.writable() or not os.getenv("COURSES_MASTERY_HOME"):
        return False
    with connect() as db:
        row = db.execute("""SELECT c.id FROM learning_outcome_changes c
            JOIN learning_enrollments e ON e.id=c.enrollment
            WHERE NOT e.frozen AND e.generation=c.generation
            AND ((c.status='preparing' AND c.revision_phase IN ('prepare','prepare_native','preview','preview_sent'))
                OR (c.status='accepted' AND c.revision_phase IN ('preview_ready','commit_sent')))
            AND (%s OR c.revision_phase IN ('preview_sent','commit_sent'))
            AND (c.expires IS NULL OR c.expires<=clock_timestamp())
            ORDER BY c.created FOR UPDATE OF e,c SKIP LOCKED LIMIT 1""",
            (release.deeptutor_live(),)).fetchone()
        if not row:
            return False
        ident, lease = row[0], uid()
        db.execute("""UPDATE learning_outcome_changes SET lease=%s,expires=now()+interval '10 minutes'
            WHERE id=%s""", (lease, ident))
        change = work.one(db, "SELECT * FROM learning_outcome_changes WHERE id=%s", (ident,))
    phase, revision = change["revision_phase"], change["revision"]
    if not release.deeptutor_live() and phase not in {"preview_sent", "commit_sent"}:
        with connect() as db:
            db.execute("""UPDATE learning_outcome_changes SET lease=NULL,expires=NULL
                WHERE id=%s AND lease=%s""", (ident, lease))
        return False
    try:
        with connect() as db:
            actor = _actor(db, change)
        if phase == "prepare":
            revision = _plan(change, actor)
            # Persist the exact plan before opening the native workspace.
            _save(change, "prepare_native", revision)
            return True
        adapter, binding = _workspace(change, actor)
        if phase == "prepare_native":
            result = adapter.prepare(binding, revision["topic"])
            if result.get("status") in {"unknown", "pending"}:
                _save(change, phase, revision, delay=True)
                return True
            work.check(authoring_jobs.valid(revision["topic"], result))
            modules = result["state"]["map"]
            by_ref = {m["client_ref"]: m["id"] for m in modules}
            ordered = change["candidate"]["order"]
            work.check(len(by_ref) == len(modules) == len(ordered) and set(by_ref) == set(ordered))
            revision["module_order"] = [by_ref[k] for k in ordered]
            revision["base_revision"] = result["state"]["path_revision"]
            _save(change, "preview", revision)
            return True
        elif phase == "preview":
            command = _id(ident, "preview")
            _sent(change, "preview_sent")
            result = adapter.revise(binding, session_ref=ident, command_id=command, action="preview",
                module_order=revision["module_order"], base_revision=revision["base_revision"])
        elif phase == "preview_sent":
            result = adapter.recover_revision(binding, session_ref=ident, command_id=_id(ident, "preview"))
        elif phase == "preview_ready":
            command = _id(ident, "commit")
            _sent(change, "commit_sent")
            result = adapter.revise(binding, session_ref=ident, command_id=command, action="commit",
                preview_id=revision["receipt"]["preview_id"], base_revision=revision["base_revision"])
        else:
            result = adapter.recover_revision(binding, session_ref=ident, command_id=_id(ident, "commit"))
        if result.get("status") == "unknown":
            _save(change, "preview_sent" if phase in ("preview", "preview_sent") else "commit_sent",
                  revision, delay=True)
        elif result.get("status") != "confirmed":
            _save(change, phase, revision, "rejected")
        elif phase in ("preview", "preview_sent"):
            receipt = result["receipt"]
            work.check(receipt["base_revision"] == revision["base_revision"]
                and receipt["proposed_module_order"] == revision["module_order"]
                and receipt.get("preview_id") and receipt.get("changes_digest"))
            revision["receipt"] = receipt
            _save(change, "preview_ready", revision, "proposed",
                  fingerprint=digest([change["digest"], receipt]))
        else:
            receipt = result["receipt"]
            work.check(receipt.get("current_matches") and receipt.get("preview_id") == revision["receipt"]["preview_id"]
                and [m["id"] for m in receipt["state"]["map"]] == revision["module_order"])
            work.check(receipt.get("applied_revision") == revision["base_revision"] + 1)
            revision["applied_revision"] = receipt["applied_revision"]
            _save(change, "committed", revision)
    except (Failure, LibraryFailure, GuardDenied, RuntimeError, OSError, ValueError, KeyError):
        log.exception("Personal revision %s could not complete", ident)
        # A sent command may already have been applied. Only read it again.
        with connect() as db:
            current = work.one(db, "SELECT revision_phase FROM learning_outcome_changes WHERE id=%s", (ident,))
        sent = current["revision_phase"] in ("preview_sent", "commit_sent")
        _save(change, current["revision_phase"], revision, None if sent else "rejected", delay=sent)
    return True
