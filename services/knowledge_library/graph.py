"""Editorial graph. Every assertion and editorial decision pins both ends."""

import re
from datetime import UTC, datetime
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import catalog, fragments
from .access import access, identity, missing
from .auth import Failure


def _invalid():
    raise Failure(422, "invalid_request")


def _lock(db, cid):
    # Serialize both directions of candidate discovery, and cycle checks.
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))", (cid,))


def _actor(actor):
    return actor.app, actor.tenant, actor.principal, actor.subject


def _decision(actor, state, purpose, reason, by=None):
    return {
        "decisionId": uuid4().hex,
        "state": state,
        "purpose": purpose,
        "reason": reason,
        "by": by or actor.principal,
        "at": datetime.now(UTC).isoformat(),
    }


def _record(db, actor, ref, decision, link_id=None):
    db.execute(
        """INSERT INTO graph_decisions
       (collection,object_id,revision,fragment,link_id,purpose,decision,app,tenant,principal,subject)
       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *identity(ref),
            ref.get("fragmentId", ""),
            link_id,
            decision["purpose"],
            Jsonb(decision),
            *_actor(actor),
        ),
    )


def _latest(db, ref, purpose, link_id=None):
    row = db.execute(
        """SELECT decision FROM graph_decisions
       WHERE collection=%s AND object_id=%s AND revision=%s AND fragment=%s
       AND link_id IS NOT DISTINCT FROM %s AND purpose=%s ORDER BY sequence DESC LIMIT 1""",
        (*identity(ref), ref.get("fragmentId", ""), link_id, purpose),
    ).fetchone()
    return row[0] if row else None


def _source(db, actor, ref):
    return catalog.authorized(db, actor, ref, "discover")[0]


def _check_link(db, actor, link):
    source, target = link["from"], link["to"]
    origin = _source(db, actor, source)
    for end in (target, link["provenance"]):
        if "collectionId" in end:
            if end["collectionId"] != source["collectionId"]:
                _invalid()
            _source(db, actor, end)
    if "objectId" in target and identity(source) == identity(target):
        _invalid()
    role = link["role"]
    if role in {"translation", "evidence", "prerequisite"}:
        if (
            "objectId" not in target
            or _source(db, actor, target)["kind"] != "knowledge"
        ):
            _invalid()
        if (
            origin["kind"]
            != {
                "translation": "resource",
                "evidence": "source",
                "prerequisite": "knowledge",
            }[role]
        ):
            _invalid()
    if role in {"assess", "practice"} and not link.get("observedAction"):
        _invalid()
    return origin


def _propose(db, actor, link, purpose, reason, *, automatic=False, trusted=False):
    source = link["from"]
    fields = (
        *identity(source),
        source.get("fragmentId", ""),
        Jsonb(link["to"]),
        link["role"],
        link["scope"],
    )
    row = db.execute(
        """SELECT id,link FROM graph_links WHERE collection=%s AND object_id=%s AND revision=%s
            AND fragment=%s AND target=%s AND role=%s AND applicability=%s""",
        fields,
    ).fetchone()
    if row:
        lid = row[0]
        if not automatic:
            _check_link(db, actor, row[1])
    else:
        lid = uuid4().hex
        db.execute(
            """INSERT INTO graph_links
         (id,collection,object_id,revision,fragment,target,role,applicability,link)
         VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (lid, *fields, Jsonb(link)),
        )
    if not _latest(db, source, purpose, lid):
        state = "approved" if trusted and link["role"] == "topic" else "proposed"
        _record(
            db,
            actor,
            source,
            _decision(actor, state, purpose, reason, "rules.v1" if automatic else None),
            lid,
        )
    return lid


def _incident(db, ref):
    cid, oid, rev = identity(ref)
    return db.execute(
        """SELECT id,link FROM graph_links WHERE collection=%s AND
          ((object_id=%s AND revision=%s) OR (target->>'objectId'=%s AND target->>'revision'=%s))
          ORDER BY id""",
        (cid, oid, rev, oid, str(rev)),
    ).fetchall()


def _evidence(db, actor, doc, purpose, *, seen=frozenset()):
    ref = catalog.reference(doc)
    evidence = list(doc["knowledge"]["evidence"])
    for lid, link in _incident(db, ref):
        if link["role"] != "evidence" or link["to"] != ref:
            continue
        decision = _latest(db, link["from"], purpose, lid)
        if decision and decision["state"] == "approved":
            evidence.append(
                {
                    "source": link["from"],
                    "location": link["scope"][:500],
                    "basis": link["basis"],
                }
            )
    for e in evidence:
        # A discovery grant alone must not unlock a published derivation.
        source = catalog.authorized(
            db, actor, e["source"], purpose, seen | {identity(ref)}
        )[0]
        if "fragmentId" in e["source"]:
            fragments.select(source, e["source"], purpose)
        if source["kind"] != "source":
            _invalid()
        if _blocked(db, e["source"], purpose):
            missing()
    return evidence


def _blocked(db, ref, purpose):
    for key in [ref, catalog.reference(ref)] if "fragmentId" in ref else [ref]:
        decision = _latest(db, key, purpose)
        if decision and decision["state"] in {"rejected", "suspended"}:
            return True
    return False


def require_approved(db, actor, ref, purpose, *, doc=None, seen=frozenset()):
    if _blocked(db, ref, purpose):
        missing()
    doc = doc or catalog.authorized(db, actor, ref, purpose)[0]
    if doc["kind"] == "knowledge":
        decision = _latest(db, ref, purpose)
        if (
            not decision
            or decision["state"] != "approved"
            or not _evidence(db, actor, doc, purpose, seen=seen)
        ):
            missing()


def _check_cycle(db, ref, target, replacement=False):
    if replacement:
        rows = db.execute(
            """SELECT DISTINCT ON (object_id,revision) object_id,revision,targets
             FROM graph_replacements WHERE collection=%s ORDER BY object_id,revision,sequence DESC""",
            (ref["collectionId"],),
        )
    else:
        rows = db.execute(
            """SELECT object_id,revision,jsonb_build_array(target) FROM graph_links l
            WHERE collection=%s AND role='prerequisite' AND EXISTS
             (SELECT 1 FROM (SELECT DISTINCT ON (purpose) decision FROM graph_decisions d
               WHERE d.link_id=l.id ORDER BY purpose,sequence DESC) x WHERE decision->>'state'='approved')""",
            (ref["collectionId"],),
        )
    edges = {}
    for oid, rev, targets in rows:
        edges.setdefault((oid, rev), set()).update(identity(t)[1:] for t in targets)
    pending = [identity(target)[1:]]
    seen = set()
    while pending:
        item = pending.pop()
        if item == identity(ref)[1:]:
            _invalid()
        if item not in seen:
            pending.extend(edges.get(item, ()))
            seen.add(item)


def _replace(db, actor, body, doc):
    ref = body["ref"]
    if "fragmentId" in ref or doc["kind"] not in {"knowledge", "concept"}:
        _invalid()
    targets = [body["into"]] if "into" in body else body.get("parts", [])
    if not targets:
        latest = db.execute(
            """SELECT targets FROM graph_replacements WHERE collection=%s AND object_id=%s
               AND revision=%s ORDER BY sequence DESC LIMIT 1""",
            identity(ref),
        ).fetchone()
        if not latest or not latest[0]:
            _invalid()
        for old in latest[0]:
            _source(db, actor, old)
    if len({t["objectId"] for t in targets}) != len(targets):
        _invalid()
    for target in targets:
        if (
            target["collectionId"] != ref["collectionId"]
            or "fragmentId" in target
            or target["objectId"] == ref["objectId"]
            or _source(db, actor, target)["kind"] != doc["kind"]
        ):
            _invalid()
        _check_cycle(db, ref, target, True)
    decision = _decision(actor, "approved", "review", body["reason"])
    db.execute(
        """INSERT INTO graph_replacements
        (collection,object_id,revision,action,targets,decision,app,tenant,principal,subject)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            *identity(ref),
            body["action"],
            Jsonb(targets),
            Jsonb(decision),
            *_actor(actor),
        ),
    )


def review(db, actor, body):
    action = body["action"]
    ref = body["link"]["from"] if action == "propose" else body["ref"]
    cid = ref["collectionId"]
    access(db, actor, cid, "review", ref)
    doc = _source(db, actor, ref)
    _lock(db, cid)
    result = {"ref": ref}
    if action == "propose":
        _check_link(db, actor, body["link"])
        result["linkId"] = _propose(
            db, actor, body["link"], body["purpose"], body["reason"]
        )
    elif action in {"merge", "split", "undo"}:
        _replace(db, actor, body, doc)
    else:
        lid = body.get("linkId")
        purpose = body["purpose"]
        previous = _latest(db, ref, purpose, lid)
        if "expectedDecisionId" in body and (
            not previous or previous["decisionId"] != body["expectedDecisionId"]
        ):
            raise Failure(409, "stale_version")
        if lid:
            if not previous:
                missing()
            link = db.execute(
                "SELECT link FROM graph_links WHERE id=%s", (lid,)
            ).fetchone()[0]
            _check_link(db, actor, link)
            if action == "approve" and link["role"] == "prerequisite":
                _check_cycle(db, ref, link["to"])
            if (
                action == "approve"
                and link["role"] == "demonstrate"
                and doc.get("asset", {}).get("representation") == "description"
            ):
                _invalid()
            result["linkId"] = lid
        elif (
            action == "approve"
            and doc["kind"] == "knowledge"
            and not _evidence(db, actor, doc, purpose)
        ):
            _invalid()
        state = {"approve": "approved", "reject": "rejected", "suspend": "suspended"}[
            action
        ]
        _record(db, actor, ref, _decision(actor, state, purpose, body["reason"]), lid)
    return cid, result


def _tokens(values):
    return {w for v in values for w in re.findall(r"\w+", v.casefold()) if len(w) >= 4}


def _suggest(db, actor, resource, target):
    to = catalog.reference(target)
    origin = catalog.reference(resource)
    direct = to in resource.get("dependencies", []) and target["kind"] == "concept"
    terms = _tokens(
        [
            target["title"],
            *target.get("aliases", []),
            *target.get("knowledge", {}).get("aliases", []),
        ]
    )
    labels = [(origin, resource["title"])]
    labels.extend(
        ({**origin, "fragmentId": f["fragmentId"]}, f.get("label", ""))
        for f in resource.get("fragments", [])
        if f["classification"] in {"open", "prompt"}
    )
    for ref, label in labels:
        explicit = direct and ref == origin
        if not explicit and not terms.intersection(_tokens([label])):
            continue
        role = "topic"
        reason = (
            "Явная ссылка на понятие"
            if explicit
            else "Совпали термины. Требуется проверка контекста"
        )
        if target["kind"] == "knowledge":
            role = {
                "audio": "explain",
                "video": "demonstrate",
                "image": "demonstrate",
                "animation": "demonstrate",
                "quiz": "assess",
            }.get(resource["format"], "explain")
            if resource["language"] != target["language"] and to in resource.get(
                "dependencies", []
            ):
                role = "translation"
            if (
                role == "demonstrate"
                and resource["asset"].get("representation") == "description"
            ):
                reason = "Есть только описание. Видимость кадров не подтверждена"
        link = {
            "from": ref,
            "to": to,
            "role": role,
            "scope": "default",
            "basis": reason,
            "provenance": ref,
        }
        if role == "assess":
            link["observedAction"] = resource["observedAction"]
        _propose(db, actor, link, "display", reason, automatic=True, trusted=explicit)


def imported(db, actor, doc):
    """Compare both arrival orders without searching outside the authorized collection."""
    cid = doc["collectionId"]
    _lock(db, cid)
    try:
        _source(db, actor, catalog.reference(doc))
    except Failure as exc:
        if exc.status == 404:
            return
        raise
    if doc["kind"] == "knowledge":
        concept = doc["knowledge"]["concept"]
        if concept["collectionId"] == cid:
            link = {
                "from": catalog.reference(doc),
                "to": concept,
                "role": "topic",
                "scope": "default",
                "basis": "Понятие указано в карточке",
                "provenance": concept,
            }
            _propose(
                db, actor, link, "display", link["basis"], automatic=True, trusted=True
            )
    if doc["kind"] == "source":
        return
    kinds = ["knowledge", "concept"] if doc["kind"] == "resource" else ["resource"]
    for oid, rev in db.execute(
        """SELECT DISTINCT ON (object_id) object_id,revision FROM revisions
                                 WHERE collection=%s AND kind=ANY(%s) ORDER BY object_id,revision DESC""",
        (cid, kinds),
    ):
        try:
            other = _source(
                db, actor, {"collectionId": cid, "objectId": oid, "revision": rev}
            )
        except Failure as exc:
            if exc.status == 404:
                continue
            raise
        if doc["kind"] == "resource":
            _suggest(db, actor, doc, other)
        else:
            _suggest(db, actor, other, doc)


def _public(decision, editor):
    return decision if editor else {**decision, "reason": "Проверено редактором"}


def _relation(db, actor, ref, lid, link, editor, purpose):
    if "fragmentId" in ref and ref not in (link["from"], link["to"]):
        return None
    decision = db.execute(
        """SELECT decision FROM graph_decisions WHERE link_id=%s
         AND (%s OR purpose=%s) ORDER BY sequence DESC LIMIT 1""",
        (lid, editor, purpose),
    ).fetchone()
    if not decision or not editor and decision[0]["state"] != "approved":
        return None
    for end in (link["from"], link["to"], link["provenance"]):
        if "objectId" not in end:
            continue
        doc = _source(db, actor, end)
        if "fragmentId" in end:
            part = next(
                f for f in doc["fragments"] if f["fragmentId"] == end["fragmentId"]
            )
            if not fragments.visible(part, purpose):
                return None
        if not editor:
            require_approved(db, actor, end, purpose)
    if not editor:
        # Editorial notes may contain worked answers or private reviewer context.
        link = {
            **link,
            "basis": "Подтверждённая связь",
            "scope": "В пределах указанного фрагмента",
        }
        link.pop("observedAction", None)
    return {"linkId": lid, "link": link, "decision": _public(decision[0], editor)}


def _coverage(doc, request, item, relations, editor):
    role = request["role"]
    fmt = request["format"]
    coverage = {
        "format": fmt,
        "role": role,
        "state": "missing",
        "reason": "Нет прямой подтверждённой связи для этой роли и формата",
    }
    language_matches = doc["language"] == request.get("language", doc["language"])
    if role == "topic" and fmt == item["format"] and language_matches:
        coverage = {"format": fmt, "role": role, "state": "available"}
    own = item.get("decision")
    if (
        doc["kind"] == "knowledge"
        and language_matches
        and fmt == "text"
        and role == "explain"
        and own
        and own["state"] == "approved"
    ):
        coverage = {"format": fmt, "role": role, "state": "available"}
    candidates = [r for r in relations if r["link"]["role"] == role]
    approved = [r for r in candidates if r["decision"]["state"] == "approved"]
    if approved:
        coverage = {
            "format": fmt,
            "role": role,
            "state": "available",
            "covered": [r["linkId"] for r in approved][:100],
        }
    elif candidates and editor:
        last = candidates[-1]["decision"]
        coverage["reason"] = last["reason"]
        coverage["state"] = {"suspended": "suspended", "proposed": "pending"}.get(
            last["state"], "missing"
        )
    if criteria := request.get("criteria"):
        if len({t["criterionId"] for t in criteria}) != len(criteria):
            _invalid()
        targets = [r["link"]["to"] for r in approved]
        covered = [t["criterionId"] for t in criteria if t in targets]
        gaps = [t["criterionId"] for t in criteria if t not in targets]
        coverage = {
            "format": fmt,
            "role": role,
            "covered": covered,
            "missing": gaps,
            "state": "available" if not gaps else "partial" if covered else "missing",
        }
        if gaps:
            coverage["reason"] = (
                "Нет подтверждённой связи с частью критериев в указанной версии"
            )
    if own and own["state"] in {"rejected", "suspended"}:
        coverage = {
            "format": fmt,
            "role": role,
            "state": "suspended",
            "reason": own["reason"],
        }
    item["coverage"] = coverage


def decorate(db, actor, ref, request, doc, item):
    purpose = request["purpose"]
    editor = purpose == "review"
    if editor:
        if "knowledge.review" not in actor.permissions:
            raise Failure(403, "forbidden")
        access(db, actor, ref["collectionId"], "review", ref)
    elif purpose != "discover":
        require_approved(db, actor, ref, purpose)
    output = {"relations": []}
    if editor:
        own = db.execute(
            """SELECT decision FROM graph_decisions WHERE collection=%s AND object_id=%s
           AND revision=%s AND fragment=%s AND link_id IS NULL ORDER BY sequence DESC LIMIT 1""",
            (*identity(ref), ref.get("fragmentId", "")),
        ).fetchone()
        decision = own[0] if own else None
    else:
        decision = _latest(db, ref, purpose)
    if decision and (editor or decision["state"] == "approved"):
        item["decision"] = _public(decision, editor)
    if doc["kind"] == "knowledge" and (
        editor or purpose not in {"discover", "assess", "evaluate", "model"}
    ):
        _source(db, actor, doc["knowledge"]["concept"])
        evidence = _evidence(
            db, actor, doc, decision["purpose"] if decision else "display"
        )
        output["knowledge"] = {**doc["knowledge"], "evidence": evidence[:100]}
    visible_ids = []
    matched = []
    for lid, link in _incident(db, ref):
        try:
            rel = _relation(db, actor, ref, lid, link, editor, purpose)
            if not rel:
                continue
            source = _source(db, actor, link["from"])
        except Failure as exc:
            if exc.status == 404:
                continue
            raise
        visible_ids.append(lid)
        output["relations"].append(rel)
        if source.get("format", "text") == request["format"] and source[
            "language"
        ] == request.get("language", source["language"]):
            matched.append(rel)
    if editor:
        rows = db.execute(
            """SELECT decision FROM graph_decisions
            WHERE (link_id IS NULL AND collection=%s AND object_id=%s AND revision=%s AND fragment=%s)
              OR link_id=ANY(%s) ORDER BY sequence DESC LIMIT 900""",
            (*identity(ref), ref.get("fragmentId", ""), visible_ids),
        )
        output["history"] = [r[0] for r in rows]
    for i, (targets, decision) in enumerate(
        db.execute(
            """SELECT targets,decision FROM graph_replacements
         WHERE collection=%s AND object_id=%s AND revision=%s ORDER BY sequence DESC LIMIT 100""",
            identity(ref),
        )
    ):
        try:
            for t in targets:
                _source(db, actor, t)
        except Failure as exc:
            if exc.status == 404:
                continue
            raise
        if i == 0:
            output["replacements"] = targets
        if editor:
            output["history"].append(decision)
    _coverage(doc, request, item, matched, editor)
    return output
