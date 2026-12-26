"""Private, independently retriable authoring blocks. No model calls in SQL transactions."""

import json
import logging
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..engine.deeptutor.guard import GuardDenied, LessonGuard, SourceFragment
from ..http.auth import authorize, require
from ..storage import connect, digest, uid
from . import mastery_guard, release, work

log = logging.getLogger(__name__)


def enabled():
    return os.getenv("COURSES_DEEPTUTOR_AUTHORING") == "1"


def visuals(m, key):
    return sorted({"table_graph" for p in m["placements"].values()
                         if p["goal"] == key and p["purpose"] == "teach"
                         and p["mandatory"] and p["format"] in {"graph", "table"}} |
                        {"table_graph" for s in m["steps"].values()
                         if key in {m["placements"][p]["goal"] for p in s["placements"]
                                    if p in m["placements"]}
                         and s["view"] in {"graph", "distance-graph", "table"}})


def author_refs(grants):
    return list(dict.fromkeys(SourceFragment(
        **{k: g[k] for k in ("collection_id", "object_id", "revision", "fragment_id", "sha256")},
        role="author", text="").key for g in grants))


def plan(actor, draft, *, intent_context=None):
    """Pin only licensed teaching text for each goal. Never include assessment keys."""
    try:
        grants = mastery_guard._collect(actor, draft.manifest)
    except GuardDenied:
        grants = []
    m = draft.manifest
    blocks = []
    entry_goal = next((m["placements"][p]["goal"] for p in m["steps"][m["entry"]]["placements"]
                       if p in m["placements"]), None)
    for key, goal in m["goals"].items():
        selected = [g for g in grants if key in g["goals"]]
        visual = visuals(m, key)
        topic = {"title": goal["title"], "description": goal["title"], "required": goal["mandatory"],
                 "teaching_language": ((intent_context or {}).get("languages") or {}).get("explanation")
                    or m.get("teachingLanguage") or os.getenv("COURSES_TEACHING_LANGUAGE", "ru"),
                 "program_title": m["title"], "entry_goal": key == entry_goal, "objectives": [{
            "id": key, "title": goal["title"],
            "description": ". ".join(m["criteria"][c]["action"] for c in goal["criteria"]),
            "prerequisite_ids": list(goal["prerequisites"]), "required_visual_tasks": visual,
            "source_refs": author_refs(selected),
        }]}
        if intent_context:
            topic["learner_context"] = intent_context
        refs = [{k: v for k, v in g.items() if k != "text"} for g in selected]
        blocks.append({"id": key, "title": goal["title"], "required": goal["mandatory"],
                       "topic": topic, "grants": refs})
    for key, p in m["placements"].items():
        if p["format"] == "audio" and not p["mandatory"]:
            blocks.append({"id": "format-" + key, "title": "Дополнительное аудио · " + key,
                           "required": False, "topic": {"title": "Дополнительное аудио · " + key,
                           "required": False, "objectives": [], "format": "audio"}, "grants": []})
    return tuple(blocks)


def save(db, preview, blocks, report):
    limit = int(os.getenv("COURSES_AUTHORING_TOKEN_LIMIT", "250000"))
    if limit <= 0:
        raise Failure(409, "paused")
    for block in blocks:
        ready = bool(block["grants"])
        status = "pending" if ready else "incomplete"
        reason = ("Ожидается подготовка." if ready else
                  "Озвучка не подготовлена." if block["topic"].get("format") == "audio"
                  else "Нет разрешённой учебной опоры.")
        db.execute("""INSERT INTO learning_authoring_blocks
          (preview,block,topic,grants,token_limit,status,reason) VALUES(%s,%s,%s,%s,%s,%s,%s)""",
          (preview, block["id"], Jsonb(block["topic"]), Jsonb(block["grants"]), limit, status, reason))
    first = next((b["id"] for b in blocks if b["grants"]), None)
    if first:
        db.execute("INSERT INTO learning_authoring_jobs(id,preview,block,status) VALUES(%s,%s,%s,'queued')",
                   (uid(), preview, first))
    refresh(db, preview, report)


def refresh(db, preview, report=None):
    if report is None:
        report = db.execute("SELECT report FROM learning_previews WHERE id=%s FOR UPDATE", (preview,)).fetchone()[0]
    rows = db.execute("""SELECT block,topic,status,reason,grants FROM learning_authoring_blocks
                         WHERE preview=%s ORDER BY block""", (preview,)).fetchall()
    blocks = [{"id": key, "title": topic["title"], "status": status, "reason": reason,
               "required": topic.get("required", True), "retryable": bool(grants) and status == "incomplete"}
              for key, topic, status, reason, grants in rows]
    report["readiness"] = {"blocks": blocks}
    base = db.execute("SELECT compiled,digest FROM learning_previews WHERE id=%s", (preview,)).fetchone()
    report["publishable"] = bool(base[0]) and all(b["status"] == "ready" for b in blocks if b["required"])
    if report["publishable"]:
        topic = outline_for(db, preview)
        report["digest"] = digest([base[1], topic["outline_digest"]])
    else:
        report["digest"] = base[1]
    db.execute("UPDATE learning_previews SET report=%s WHERE id=%s", (Jsonb(report), preview))


def retry(db, actor, preview, version, key, data):
    from . import mastery, previews
    fp = digest(["retryDraft", {"id": preview}, data, version])
    prior = mastery._receipt(db, actor, key, fp)
    if prior:
        return prior
    row = previews._get(db, actor, preview)
    work.check(row["report"]["version"] == version)
    block = work.one(db, """SELECT * FROM learning_authoring_blocks WHERE preview=%s AND block=%s
                           FOR UPDATE""", (preview, data["blockId"]))
    work.check(block["status"] == "incomplete" and block["grants"])
    work.check(all(g["placement"]["goal"] == data["blockId"] and g["goals"] == [data["blockId"]]
                   for g in block["grants"])
               and set(block["topic"]["objectives"][0]["source_refs"]) == set(author_refs(block["grants"])))
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,73))", (preview,))
    work.check(not db.execute("""SELECT 1 FROM learning_authoring_jobs WHERE preview=%s
                                 AND status IN ('queued','sent','unknown')""", (preview,)).fetchone())
    unresolved = db.execute("""SELECT 1 FROM learning_authoring_spend
                               WHERE preview=%s AND block=%s AND used IS NULL""",
                            (preview, data["blockId"])).fetchone()
    work.check(not unresolved)
    job = uid()
    db.execute("INSERT INTO learning_authoring_jobs(id,preview,block,status) VALUES(%s,%s,%s,'queued')",
               (job, preview, data["blockId"]))
    db.execute("""UPDATE learning_authoring_blocks SET status='pending',reason='Ожидается подготовка.'
                  WHERE preview=%s AND block=%s""", (preview, data["blockId"]))
    refresh(db, preview)
    return mastery._store_receipt(db, actor, key, fp, job, version, "confirmed", preview)


def _actor(db, preview):
    row = work.one(db, "SELECT app_id,tenant_id,subject_id FROM learning_previews WHERE id=%s", (preview,))
    owner = row["app_id"], row["tenant_id"], row["subject_id"]
    revision = db.execute("SELECT revision FROM accounts WHERE app_id=%s AND tenant_id=%s AND subject_id=%s",
                          owner).fetchone()
    if not revision:
        raise GuardDenied("account_unavailable")
    actor = authorize(db, *owner, revision[0])
    require(actor, "learn" if "learn" in actor.grants else "publish")
    return actor


def _lease(db, job):
    return db.execute("""SELECT 1 FROM learning_authoring_jobs WHERE id=%s AND lease=%s
                         AND status='sent' AND expires>clock_timestamp()""",
                      (job["id"], job["lease"])).fetchone() is not None


def _guard(job, actor, grants, identity):
    fragments = tuple({s.key: s for s in (SourceFragment(**{**{k: g[k] for k in
        ("collection_id", "object_id", "revision", "fragment_id", "role", "text", "sha256")},
        "role": "author"}) for g in grants)}.values())
    def auth(binding, stage, guard):
        if binding != job["binding"] or guard.identity() != identity:
            return False
        if not release.deeptutor_live() and stage in {"model", "create", "turn", "tool_execute"}:
            return False
        with connect() as db:
            current = _actor(db, job["preview"])
            if current.owner != actor.owner or current.revision != actor.revision or not _lease(db, job):
                return False
        mastery_guard._check_grants(current, grants)
        with connect() as db:
            return _lease(db, job)
    def reserve(binding, request, amount):
        if binding != job["binding"]:
            return False
        with connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,72))",
                       (job["preview"],))
            if not _lease(db, job):
                return False
            for block in job["budget_blocks"]:
                limit = db.execute("SELECT token_limit FROM learning_authoring_blocks WHERE preview=%s AND block=%s",
                                   (job["preview"], block)).fetchone()[0]
                used, unknown = db.execute("""SELECT coalesce(sum(used),0), count(*) FILTER (WHERE used IS NULL)
                     FROM learning_authoring_spend WHERE preview=%s AND block=%s""",
                     (job["preview"], block)).fetchone()
                if unknown or used + amount > limit:
                    return False
            for block in job["budget_blocks"]:
                db.execute("INSERT INTO learning_authoring_spend VALUES(%s,%s,%s,%s,%s,NULL)",
                           (job["preview"], block, request, job["id"], amount))
            return True
    def settle(binding, request, usage):
        total = (usage or {}).get("total_tokens")
        if binding != job["binding"] or type(total) is not int or total < 0:
            return
        with connect() as db:
            count = db.execute("""UPDATE learning_authoring_spend SET used=%s WHERE preview=%s AND job=%s
               AND request=%s AND reserved>=%s AND (used IS NULL OR used=%s)""",
               (total, job["preview"], job["id"], request, total, total)).rowcount
            if count != len(job["budget_blocks"]):
                raise GuardDenied("invalid_usage")
    return LessonGuard(scope=actor.owner, generation=job["preview"],
                       sources=fragments, selected=tuple(s.key for s in fragments),
                       tools=frozenset({"mastery_build"}), purpose="authoring",
                       max_output_tokens=1024, max_input_bytes=1_000_000,
                       authorize=auth, reserve=reserve, settle=settle)


def valid(topic, result):
    if result.get("authoring", {}).get("status") != "complete":
        return False
    points = [p for m in result.get("state", {}).get("map", []) for p in m.get("knowledge_points", [])]
    expected = topic["objectives"]
    if len(points) != len(expected) or {p.get("client_ref") for p in points} != {o["id"] for o in expected}:
        return False
    by_id = {p["client_ref"]: p for p in points}
    for o in expected:
        point = by_id[o["id"]]
        if not set(o["required_visual_tasks"]) <= set(point.get("required_visual_tasks", [])):
            return False
        if set(point.get("source_refs", [])) != set(o["source_refs"]):
            return False
        actual = set(point.get("prerequisite_ids", []))
        if actual != {by_id[k]["id"] for k in o["prerequisite_ids"]}:
            return False
    return True


def order(objectives, priority=()):
    remaining = {o["id"]: o for o in objectives}
    ordered, done = [], set()
    while remaining:
        ready = [key for key, o in remaining.items() if set(o.get("prerequisite_ids", [])) <= done]
        work.check(ready)
        key = min(ready, key=lambda k: (k not in priority, k))
        ordered.append(remaining.pop(key))
        done.add(key)
    return ordered


def bundle(rows):
    """Keep only blocks whose licensed prerequisites are also available."""
    eligible = {key for key, topic, refs in rows if refs}
    while True:
        reduced = {key for key, topic, _ in rows if key in eligible
                   and set(topic["objectives"][0]["prerequisite_ids"]) <= eligible}
        if reduced == eligible:
            break
        eligible = reduced
    objectives, grants = [], {}
    for key, topic, refs in rows:
        if key not in eligible:
            continue
        objectives.extend(topic["objectives"])
        for ref in refs:
            grants[digest([ref["collection_id"], ref["object_id"], ref["revision"], ref["fragment_id"]])] = ref
    priority = {key for key, topic, _ in rows if topic.get("entry_goal")}
    ordered = order(objectives, priority)
    title = next((t["program_title"] for _, t, _ in rows if t.get("program_title")), "Учебная программа")
    return {"title": title, "description": title, "objectives": ordered}, list(grants.values()), eligible


def prepared_rows(rows):
    import copy

    prepared = []
    for key, topic, refs, draft, *_ in rows:
        proposal = (draft or {}).get("proposal")
        if proposal and topic.get("objectives"):
            topic = copy.deepcopy(topic)
            topic["objectives"][0]["description"] += "\nПредложение преподавателя: " + proposal
        else:
            refs = []
        prepared.append((key, topic, refs))
    return prepared


def outline_for(db, preview):
    rows = db.execute("""SELECT block,topic,grants,draft FROM learning_authoring_blocks
                         WHERE preview=%s ORDER BY block""", (preview,)).fetchall()
    prepared = prepared_rows(rows)
    topic, grants, _ = bundle(prepared)
    # Keep generated proposals separate from the approved objectives.
    original = {key: (t, draft) for key, t, _, draft, *_ in rows}
    topic["proposals"] = {}
    for objective in topic["objectives"]:
        t, draft = original[objective["id"]]
        objective["description"] = t["objectives"][0]["description"]
        topic["proposals"][objective["id"]] = draft["proposal"]
    topic["source_digests"] = {author_refs([g])[0]: g["sha256"] for g in grants}
    topic["source_bindings"] = source_bindings(db, preview)
    context = next((t.get("learner_context") for _, t, *_ in rows if t.get("learner_context")), None)
    if context:
        topic["learner_context"] = context
        topic["teaching_language"] = ((context.get("languages") or {}).get("explanation") or "ru")
    topic["outline_digest"] = digest(topic)
    return topic


def source_bindings(db, preview):
    """Pinned relationships, including identities used by older previews."""
    rows = db.execute("SELECT grants FROM learning_authoring_blocks WHERE preview=%s ORDER BY block",
                      (preview,)).fetchall()
    bindings = [{k: g[k] for k in ("placement", "fragment_id", "role", "sha256", "goals")}
                for (grants,) in rows for g in grants]
    return sorted(bindings, key=digest)


def valid_block(topic, result):
    points = [p for m in result.get("state", {}).get("map", []) for p in m.get("knowledge_points", [])]
    by_id = {p.get("client_ref"): p for p in points}
    if len(by_id) != len(points):
        return False
    o = topic["objectives"][0]
    p = by_id.get(o["id"])
    deps = o["prerequisite_ids"]
    return bool(p and all(k in by_id for k in deps)
                and set(p.get("prerequisite_ids", [])) == {by_id[k]["id"] for k in deps}
                and set(p.get("required_visual_tasks", [])) == set(o["required_visual_tasks"])
                and set(p.get("source_refs", [])) == set(o["source_refs"]))


def verify(actor, preview, draft):
    """Revalidate pinned sources and native results before publishing."""
    with connect() as db:
        rows = db.execute("""SELECT block,topic,grants,status,result,draft FROM learning_authoring_blocks
                              WHERE preview=%s""", (preview,)).fetchall()
        full_topic = outline_for(db, preview)
    if not rows:
        return
    rows = [r for r in rows if r[1].get("objectives")]
    if {r[0] for r in rows} != set(draft.manifest["goals"]):
        raise Failure(409, "incomplete_mapping")
    results = [r[4] for r in rows if r[3] == "ready"]
    if not results or not valid(full_topic, results[0]) or any(r != results[0] for r in results):
        raise Failure(409, "incomplete_mapping")
    for key, topic, grants, status, result, draft_result in rows:
        goal = draft.manifest["goals"][key]
        if not goal["mandatory"] and status != "ready":
            continue
        if (set(topic["objectives"][0]["source_refs"]) != set(author_refs(grants))
            or not draft_result or not draft_result.get("proposal")
            or _proposal(topic, draft_result["response"]) != draft_result["proposal"]):
            raise Failure(409, "incomplete_mapping")
        if status != "ready" or not result or not valid_block(topic, result):
            raise Failure(409, "incomplete_mapping")
        if topic["objectives"][0]["description"] != ". ".join(
                draft.manifest["criteria"][c]["action"] for c in goal["criteria"]):
            raise Failure(409, "incomplete_mapping")
        try:
            mastery_guard._check_grants(actor, grants)
        except GuardDenied:
            raise Failure(409, "incomplete_mapping") from None


def public_report(actor, preview):
    from . import previews

    with connect() as db:
        report = previews.report(db, actor, preview)
        rows = db.execute("""SELECT block,grants FROM learning_authoring_blocks
                             WHERE preview=%s AND status='ready'""", (preview,)).fetchall()
    if not rows:
        return report
    from copy import deepcopy
    report = deepcopy(report)
    for key, grants in rows:
        try:
            mastery_guard._check_grants(actor, grants)
        except Exception:
            log.exception("Cannot verify authoring block %s", key)
            block = next(b for b in report["readiness"]["blocks"] if b["id"] == key)
            block.update(status="failed", reason="Учебная опора недоступна.", retryable=False)
            report["publishable"] = False
    return report


def _native(home, job, actor, grants):
    from ..engine.deeptutor.mastery import MasteryAdapter

    guard = _guard(job, actor, grants, None)
    guard = _guard(job, actor, grants, guard.identity())
    return MasteryAdapter(Path(home), guard=guard)


def _load_grants(actor, refs):
    from .executor import gateway

    grants = []
    with gateway(actor) as lib:
        for ref in refs:
            text = mastery_guard._read(lib, ref["placement"])
            if mastery_guard._hash(text) != ref["sha256"]:
                raise GuardDenied("source_changed")
            grants.append({**ref, "text": text})
    return grants


def _proposal(topic, response):
    draft = response.get("draft") or {}
    modules = draft.get("modules", [])
    expected = set(topic["objectives"][0]["source_refs"])
    audit = response.get("audit") or {}
    coverage = draft.get("coverage") or {}
    if (response.get("status") != "ready" or not modules or not expected
        or not audit.get("exact") or set(audit.get("source_keys", [])) != expected
        or not coverage.get("reported") or coverage.get("missing")
        or coverage.get("covered") != coverage.get("documents")
        or coverage.get("documents", 0) < len(expected)
        or draft.get("discarded_module_count", 0)):
        return None
    materials = set()
    descriptions = []
    for module in modules:
        refs = module.get("source_refs") or []
        if (not refs or not all(isinstance(r, str) for r in refs)
            or not module.get("name") or not module.get("knowledge_points")
            or not isinstance(module.get("objective"), str) or not module["objective"].strip()):
            return None
        materials.update(refs)
        descriptions.append(module["objective"].strip())
    if materials != expected:
        return None
    return " ".join(descriptions)[:1000]


def _drafts(job, actor, home, rows):
    """Persist intent before each paid call; recovery only reads that intent."""
    from uuid import NAMESPACE_URL, uuid5

    pending = False
    for key, topic, refs, saved, command, binding in rows:
        if not refs:
            continue
        child = {**job, "block": key, "budget_blocks": [key]}
        command_id = str(uuid5(NAMESPACE_URL, digest([job["id"], key, "draft"])))
        child["binding"] = str(uuid5(NAMESPACE_URL, digest([job["id"], key, "binding"])))
        grants = _load_grants(actor, refs)
        adapter = _native(home, child, actor, grants)
        if command == command_id:
            response = adapter.read_draft(child["binding"], command_id)
        else:
            response = {"status": "absent"}
        if response.get("status") == "absent":
            if not release.deeptutor_live():
                raise _Pending()
            # The adapter's durable journal proves that no request was sent.
            # A reservation without a receipt still forbids a new dispatch.
            with connect() as db:
                if not _lease(db, job):
                    raise GuardDenied("lease_lost")
                if db.execute("""SELECT 1 FROM learning_authoring_spend
                    WHERE preview=%s AND block=%s AND (used IS NULL OR job=%s)""",
                    (job["preview"], key, job["id"])).fetchone():
                    raise _Pending()
                db.execute("""UPDATE learning_authoring_blocks SET draft_command=%s,draft_binding=%s
                              WHERE preview=%s AND block=%s""",
                           (command_id, child["binding"], job["preview"], key))
            context = topic.get("learner_context")
            context_text = (" Контекст ученика: " + json.dumps(context, ensure_ascii=False,
                            separators=(",", ":"))) if context else ""
            response = adapter.draft(child["binding"], command_id=command_id,
                                     name=topic["title"][:120],
                                     teaching_language=topic.get("teaching_language", "ru"),
                                     goal=(topic["objectives"][0]["description"][:650] +
                                           " Название модуля должно точно совпадать с названием цели." + context_text),
                                     must_cover=[f"S{i:02d}" for i, _ in enumerate(
                                         sorted(topic["objectives"][0]["source_refs"]), 1)])
        if response.get("status") == "unknown":
            pending = True
            continue
        proposal = _proposal(topic, response)
        with connect() as db:
            if not _lease(db, job):
                raise GuardDenied("lease_lost")
            db.execute("""UPDATE learning_authoring_blocks SET draft=%s
                          WHERE preview=%s AND block=%s""",
                       (Jsonb({"response": response, "proposal": proposal}), job["preview"], key))
    return pending


def tick():
    if not enabled() or not release.writable():
        return False
    with connect() as db:
        row = db.execute("""WITH candidate AS (
           SELECT id,status AS previous FROM learning_authoring_jobs WHERE (status='queued' AND %s)
             OR (status IN ('sent','unknown') AND expires<=clock_timestamp())
           ORDER BY created FOR UPDATE SKIP LOCKED LIMIT 1)
           UPDATE learning_authoring_jobs j SET status='sent',lease=%s,
             expires=now()+interval '10 minutes' FROM candidate WHERE j.id=candidate.id
           RETURNING j.id,j.preview,j.block,j.lease,candidate.previous,j.phase""",
            (release.deeptutor_live(), uid())).fetchone()
    if not row:
        return False
    job = dict(zip(("id", "preview", "block", "lease", "previous", "phase"), row))
    from uuid import NAMESPACE_URL, uuid5
    job["binding"] = str(uuid5(NAMESPACE_URL, digest(["authoring-graph", job["id"]])))
    job["budget_blocks"] = [job["block"]]
    status, reason, result, eligible = "pending", "Исход подготовки требует сверки.", None, set()
    try:
        with connect() as db:
            actor = _actor(db, job["preview"])
            rows = db.execute("""SELECT block,topic,grants,draft,draft_command,draft_binding
                FROM learning_authoring_blocks WHERE preview=%s ORDER BY block""", (job["preview"],)).fetchall()
            initial = not db.execute("SELECT 1 FROM learning_authoring_jobs WHERE preview=%s AND id<>%s",
                                     (job["preview"], job["id"])).fetchone()
        home = os.getenv("COURSES_MASTERY_HOME")
        if not home:
            raise GuardDenied("mastery_home_required")
        if job["phase"] == "drafts":
            # A retry generates only its selected block. Previously accepted
            # proposals are reused to materialize the complete graph.
            targets = [r for r in rows if r[2] and not (r[3] or {}).get("proposal")
                       and (initial or r[0] == job["block"])]
            if _drafts(job, actor, home, targets):
                raise _Pending()
            with connect() as db:
                rows = db.execute("""SELECT block,topic,grants,draft,draft_command,draft_binding
                    FROM learning_authoring_blocks WHERE preview=%s ORDER BY block""", (job["preview"],)).fetchall()
        prepared = prepared_rows(rows)
        topic, refs, eligible = bundle(prepared)
        if not eligible:
            status, reason = "incomplete", "Нет подтверждённых блоков."
        else:
            grants = _load_grants(actor, refs)
            adapter = _native(home, job, actor, grants)
            if job["phase"] == "graph":
                result = adapter.read(job["binding"])
                if result.get("authoring", {}).get("status") == "absent":
                    if not release.deeptutor_live():
                        raise _Pending()
                    result = adapter.prepare(job["binding"], topic)
            else:
                if not release.deeptutor_live():
                    raise _Pending()
                with connect() as db:
                    if not _lease(db, job):
                        raise GuardDenied("lease_lost")
                    db.execute("UPDATE learning_authoring_jobs SET phase='graph' WHERE id=%s", (job["id"],))
                result = adapter.prepare(job["binding"], topic)
            if result.get("status") in {"unknown", "pending"}:
                raise _Pending()
            status = "ready" if valid(topic, result) else "incomplete"
            reason = "" if status == "ready" else "Карта не подтверждает все цели и форматы."
    except _Pending:
        status, reason = "pending", "Исход подготовки требует сверки."
    except (TimeoutError, OSError):
        log.exception("Authoring job %s lost its provider connection", job["id"])
        status, reason = "pending", "Исход подготовки требует сверки."
    except GuardDenied:
        # A denied authorization or exhausted budget requires intervention.
        # An outstanding reservation still prevents a new paid dispatch.
        status, reason = "failed", "Допуск или бюджет недоступен."
        with connect() as db:
            unresolved = db.execute("""SELECT 1 FROM learning_authoring_spend
                WHERE preview=%s AND job=%s AND used IS NULL""", (job["preview"], job["id"])).fetchone()
        if unresolved:
            status, reason = "pending", "Расход требует сверки."
    except Exception:
        log.exception("Authoring job %s failed in phase %s", job["id"], job["phase"])
        with connect() as db:
            unresolved = db.execute("""SELECT 1 FROM learning_authoring_spend
                WHERE preview=%s AND job=%s AND used IS NULL""", (job["preview"], job["id"])).fetchone()
        status, reason = (("pending", "Расход требует сверки.") if unresolved or job["phase"] == "graph"
                          else ("failed", "Подготовка завершилась с ошибкой."))
    with connect() as db:
        if not _lease(db, job):
            return False
        db.execute("""UPDATE learning_authoring_jobs SET status=%s,lease=NULL,
                   expires=CASE WHEN %s THEN now()+interval '30 seconds' END WHERE id=%s""",
                   ("unknown" if status == "pending" else "confirmed", status == "pending", job["id"]))
        for key, block_topic, _refs in (prepared if 'prepared' in locals() else []):
            if key not in eligible:
                if status != "pending":
                    db.execute("""UPDATE learning_authoring_blocks SET status='incomplete',
                       reason='Не подтверждена цель или её предпосылка.'
                       WHERE preview=%s AND block=%s AND status='pending'""", (job["preview"], key))
                continue
            # A failed rebuild must never overwrite an earlier confirmed block.
            if status != "ready":
                db.execute("""UPDATE learning_authoring_blocks SET status=%s,reason=%s
                              WHERE preview=%s AND block=%s AND status='pending'""",
                           ("pending" if status == "pending" else "incomplete", reason, job["preview"], key))
                continue
            ready = valid_block(block_topic, result or {})
            block_status = "ready" if ready else "pending" if status == "pending" else "incomplete"
            db.execute("""UPDATE learning_authoring_blocks SET status=%s,reason=%s,result=%s
                          WHERE preview=%s AND block=%s""",
                       (block_status, "" if ready else reason,
                        Jsonb(result) if result else None, job["preview"], key))
        if status == "failed":
            db.execute("""UPDATE learning_authoring_blocks SET status='failed',reason=%s
                          WHERE preview=%s AND status='pending'""", (reason, job["preview"]))
        elif status == "pending" and not eligible:
            db.execute("""UPDATE learning_authoring_blocks SET status='pending',reason=%s
                          WHERE preview=%s AND block=%s""", (reason, job["preview"], job["block"]))
        refresh(db, job["preview"])
    return True


class _Pending(Exception):
    pass
