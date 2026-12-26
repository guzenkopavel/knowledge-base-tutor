"""Revision repository. Every projection resolves current rights recursively."""

import base64
import json
from contextvars import ContextVar
from hashlib import sha256

from psycopg.types.json import Jsonb

from . import assets, fragments
from .access import access, identity, missing
from .auth import Failure

_locked_revisions = ContextVar("library_locked_revisions", default=None)
_locked_access = ContextVar("library_locked_access", default=None)


def _access(db, actor, cid, purpose, ref):
    # access() holds a shared collection lock. Grant changes take an exclusive
    # lock on that collection, so this result remains valid until commit.
    rows = _locked_access.get()
    key = (id(db), actor.app, actor.tenant, actor.subject, actor.principal,
           actor.permissions, cid, purpose, ref["objectId"], ref["revision"])
    if rows is not None and key in rows:
        rights, policy = rows[key]
        return set(rights), policy
    rights, policy = access(db, actor, cid, purpose, ref)
    if rows is not None:
        rows[key] = frozenset(rights), policy
    return rights, policy


def _revision(db, cid, oid, rev):
    # The document is immutable and the license is locked until this request's
    # transaction ends. Cache only that row, never an authorization decision.
    rows = _locked_revisions.get()
    key = (id(db), cid, oid, rev)
    if rows is not None and key in rows:
        return rows[key]
    row = db.execute(
        """SELECT r.document,l.rights FROM revisions r JOIN licenses l USING(collection,object_id,revision)
        WHERE (collection,object_id,revision)=(%s,%s,%s) FOR SHARE OF l""",
        (cid, oid, rev),
    ).fetchone()
    if row and rows is not None:
        rows[key] = row
    return row


def reference(doc):
    return {k: doc[k] for k in ("collectionId", "objectId", "revision")}


def authorized(db, actor, ref, purpose, seen=frozenset()):
    cid, oid, rev = identity(ref)
    if purpose == "review":
        if "knowledge.review" not in actor.permissions:
            missing()
        _access(db, actor, cid, "review", ref)
        purpose = "discover"
    rights, policy = _access(db, actor, cid, purpose, ref)
    if (cid, oid, rev) in seen or len(seen) > 64:
        missing()
    row = _revision(db, cid, oid, rev)
    if not row:
        missing()
    doc, license_rights = row
    rights.intersection_update(license_rights)
    if purpose not in rights:
        missing()
    if purpose not in {"discover", "review"}:
        from . import budget

        budget.require_published(db, actor, ref, purpose)
    if "fragmentId" in ref and not any(
        f["fragmentId"] == ref["fragmentId"] for f in doc.get("fragments", [])
    ):
        missing()
    for dep in doc.get("dependencies", []):
        source, available, _ = authorized(
            db, actor, dep, purpose, seen | {(cid, oid, rev)}
        )
        if purpose in {"display", "teach", "assess", "model", "store"}:
            fragments.select(source, dep, purpose)
        if purpose in {"display", "teach", "assess", "model", "evaluate"}:
            from . import graph

            graph.require_approved(
                db, actor, dep, purpose, doc=source, seen=seen | {(cid, oid, rev)}
            )
        rights.intersection_update(available)
    for pointer, expected in evidence(doc):
        source, _, _ = authorized(
            db, actor, pointer, "discover", seen | {(cid, oid, rev)}
        )
        if source["kind"] != expected:
            missing()
    return doc, rights, policy


def evidence(doc):
    if knowledge := doc.get("knowledge"):
        yield knowledge["concept"], "concept"
        for item in knowledge["evidence"]:
            yield item["source"], "source"


def ingest(db, actor, body):
    ref = reference(body)
    cid, oid, rev = identity(ref)
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,1))",
        (json.dumps([cid, oid]),),
    )
    db.execute("SELECT id FROM collections WHERE id=%s FOR UPDATE", (cid,))
    grants, _ = access(db, actor, cid, "import", ref)
    fragments.validate(body)
    doc = body.copy()
    rights = doc.pop("rights")
    if not set(rights) <= grants:
        raise Failure(403, "forbidden")
    asset = doc.get("asset", {})
    if asset:
        if asset["kind"] == "link":
            if "link" not in rights:
                raise Failure(403, "forbidden")
        elif "store" not in rights:
            raise Failure(403, "forbidden")
    for dep, expected in [
        *((d, None) for d in doc.get("dependencies", [])),
        *evidence(doc),
    ]:
        parent, allowed, _ = authorized(db, actor, dep, "discover")
        if not expected:
            exact_copy = (
                "fragmentId" not in dep
                and parent["kind"] == "source"
                and asset.get("kind") == "inline"
                and asset == parent.get("asset")
                and parent.get("fragments") == doc.get("fragments")
                and "store" in allowed
                and set(rights) <= allowed
            )
            if not exact_copy:
                authorized(db, actor, dep, "derive")
        if expected and parent["kind"] != expected:
            raise Failure(422, "invalid_request")
        if dep["collectionId"] != cid:
            source, target = [
                db.execute(
                    "SELECT visibility FROM collections WHERE id=%s", (x,)
                ).fetchone()[0]
                for x in [dep["collectionId"], cid]
            ]
            if (
                source == "personal"
                and target != "personal"
                or source == "tenant"
                and target == "shared"
            ):
                raise Failure(403, "forbidden")
    digest = sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest()
    old = db.execute(
        """SELECT revision,digest,kind FROM revisions WHERE collection=%s AND object_id=%s ORDER BY revision DESC LIMIT 1""",
        (cid, oid),
    ).fetchone()
    if old and rev <= old[0]:
        prior = db.execute(
            """SELECT r.digest,l.rights FROM revisions r JOIN licenses l USING(collection,object_id,revision)
            WHERE (collection,object_id,revision)=(%s,%s,%s)""",
            (cid, oid, rev),
        ).fetchone()
        if not prior or prior[0] != digest:
            raise Failure(409, "stale_version")
        if set(rights) != set(prior[1]):
            from .access import collection

            collection(db, actor, cid, admin=True)
            if "knowledge.admin" not in actor.permissions:
                raise Failure(403, "forbidden")
            db.execute(
                "UPDATE licenses SET rights=%s WHERE collection=%s AND object_id=%s AND revision=%s",
                (rights, cid, oid, rev),
            )
            db.execute("UPDATE collections SET policy=policy+1 WHERE id=%s", (cid,))
        return {"ref": ref}
    if (old and (rev != old[0] + 1 or old[2] != doc["kind"])) or (not old and rev != 1):
        raise Failure(409, "stale_version")
    if asset.get("kind") == "file":
        doc["asset"] = assets.store(asset)
    terms = " ".join(
        [
            oid,
            doc["title"],
            *doc.get("aliases", []),
            *doc.get("knowledge", {}).get("aliases", []),
        ]
    )
    db.execute(
        "INSERT INTO revisions VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (cid, oid, rev, doc["kind"], digest, Jsonb(doc), terms),
    )
    db.execute("INSERT INTO licenses VALUES (%s,%s,%s,%s)", (cid, oid, rev, rights))
    from . import graph

    graph.imported(db, actor, doc)
    return {"ref": ref}


def inspect_ref(db, actor, ref, request):
    doc, rights, policy = authorized(db, actor, ref, request["purpose"])
    fmt = doc.get("format", "text")
    if request["format"] != fmt and doc["kind"] != "knowledge":
        missing()
    if "fragmentId" in ref and request["purpose"] != "evaluate":
        fragments.select(doc, ref, request["purpose"])
    if "discover" not in rights and request["purpose"] != "link":
        missing()
    item = {
        "ref": ref,
        "kind": doc["kind"],
        "title": doc["title"],
        "language": doc["language"],
        "format": fmt,
        "coverage": {"state": "available", "role": request["role"], "format": fmt},
        "access": {"rights": sorted(rights), "policyRevision": policy},
    }
    from . import graph

    if request["purpose"] == "discover":
        from . import budget

        budget.require_published(db, actor, ref, "discover")
    extra = graph.decorate(db, actor, ref, request, doc, item)
    if doc.get("fragments"):
        extra["fragments"] = [
            f for f in doc["fragments"] if fragments.visible(f, request["purpose"])
        ]
    for key in ["observedAction", "origin", "dependencies"]:
        if key in doc:
            extra[key] = doc[key]
    return item, extra


def resolve(db, actor, body):
    # A graph can revisit the same immutable revision many times. Retain its
    # locked row and collection-locked grants only while building this response.
    # Graph and publication decisions still run at each use. New requests
    # authenticate and acquire fresh locks independently.
    # In autocommit mode FOR SHARE ends with each statement. Do not reuse
    # anything unless the connection holds the locks for the whole response.
    cache = not db.autocommit
    token = _locked_revisions.set({} if cache else None)
    access_token = _locked_access.set({} if cache else None)
    try:
        return _resolve(db, actor, body)
    finally:
        _locked_access.reset(access_token)
        _locked_revisions.reset(token)


def _resolve(db, actor, body):
    entries = []
    for index, ref in enumerate(body["refs"]):
        try:
            item, extra = inspect_ref(db, actor, ref, body)
            entries.append(
                {
                    "index": index,
                    "status": "available",
                    "item": item,
                    "relations": [],
                    **extra,
                }
            )
        except Failure as exc:
            if exc.status != 404:
                raise
            entries.append({"index": index, "status": "unavailable"})
    return {"items": entries}


def search(db, actor, body):
    query = body["query"]
    rows = db.execute(
        """SELECT collection,object_id,revision FROM revisions
        WHERE (object_id=%s OR to_tsvector('simple',index_text) @@ plainto_tsquery('simple',%s))
        AND EXISTS (SELECT 1 FROM grants g WHERE g.collection=revisions.collection AND g.app=%s AND g.tenant=%s
           AND g.subject IN ('',%s) AND 'discover'=ANY(g.rights))
        ORDER BY collection,object_id,revision DESC""",
        (query, query, actor.app, actor.tenant, actor.subject),
    )
    items = []
    for cid, oid, rev in rows:
        if cid != body.get("collectionId", cid) or oid != body.get("objectId", oid):
            continue
        try:
            hit, _ = inspect_ref(
                db, actor, {"collectionId": cid, "objectId": oid, "revision": rev}, body
            )
        except Failure as exc:
            if exc.status != 404:
                raise
            continue
        if all(hit[k] == body.get(k, hit[k]) for k in ("kind", "language")):
            items.append(hit)
    cursor = body.get("cursor", "0")
    if not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 12:
        raise Failure(409, "cursor_expired")
    offset = int(cursor)
    end = offset + body.get("limit", 50)
    return {
        "items": items[offset:end],
        "total": len(items),
        **({"cursor": str(end)} if end < len(items) else {}),
    }


def read(db, actor, body):
    ref = body["ref"]
    purpose = body["purpose"]
    doc, _, _ = authorized(db, actor, ref, purpose)
    if purpose == "discover" or doc.get("format", "text") != body["format"]:
        missing()
    from . import graph

    graph.require_approved(db, actor, ref, purpose)
    if purpose == "evaluate":
        if "knowledge.evaluate" not in actor.permissions or "evaluation" not in doc:
            missing()
        return {"kind": "evaluation", "ref": ref, **doc["evaluation"]}
    selected = fragments.select(doc, ref, purpose)
    asset = doc.get("asset", {})
    if purpose == "link" and asset.get("kind") == "link":
        return {"kind": "link", "ref": ref, "url": asset["url"]}
    if purpose in {"link", "evaluate"}:
        missing()
    offset = body.get("offset", 0)
    end = offset + body.get("limit", 65536)
    result = {"ref": ref}
    if asset.get("kind") == "file":
        data = assets.load(asset)
        result.update(
            kind="chunk",
            offset=offset,
            mediaType=asset["mediaType"],
            digest=asset["digest"],
            data=base64.b64encode(data[offset:end]).decode(),
        )
    elif asset.get("kind") == "inline" or doc["kind"] in {"concept", "knowledge"}:
        data = asset.get("text", doc["title"])
        if doc["kind"] == "knowledge":
            k = doc["knowledge"]
            data = "\n".join([k["statement"], k["conditions"], k["limits"]])
        if selected and selected["locator"]["unit"] == "char":
            data = data[selected["locator"]["start"] : selected["locator"]["end"]]
        result.update(
            kind="text",
            text=data[offset:end],
            representation=asset.get("representation", "original"),
        )
    else:
        missing()
    if offset >= len(data):
        raise Failure(422, "invalid_request")
    if end < len(data):
        result["nextOffset"] = end
    return result
