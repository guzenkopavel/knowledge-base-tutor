"""Transaction boundary. Reauthorize both the original write and every replay."""

import json
from hashlib import sha256
from uuid import uuid4

from psycopg.types.json import Jsonb

from . import catalog
from .access import access, collection, create, grant, missing
from .auth import Failure


def digest(value):
    return sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def scope(actor):
    return actor.app, actor.tenant, actor.principal, actor.subject


def receipt(db, actor, row):
    if not row:
        missing()
    cid, right, result, _action = row
    if right:
        _rights, _ = access(db, actor, cid, right, result.get("ref"))
        if "ref" in result:
            catalog.authorized(db, actor, result["ref"], "discover")
    elif cid:
        collection(db, actor, cid, admin=True)
    if _action in {"enrich", "cancel", "setBudget"}:
        from . import budget

        result = budget.visible(db, actor, result)
    if "knowledge.budget" not in actor.permissions:
        result.pop("cost", None)
    return result


def dispatch(db, actor, operation, body, params, key):
    if operation == "capabilities":
        from .wire import API

        schemas = API["components"]["schemas"]
        return {
            "version": 1,
            "formats": schemas["Format"]["enum"],
            "roles": schemas["Role"]["enum"],
            "purposes": schemas["Purpose"]["enum"],
            "eventsVersion": 1,
            "maxChunkBytes": 65536,
        }
    if operation in {"events", "snapshot"}:
        from . import subscriptions

        if operation == "events":
            return subscriptions.events(db, actor, params["id"], params["after"])
        return subscriptions.snapshot(db, actor, params["id"], body["items"])
    if operation == "operation":
        return receipt(
            db,
            actor,
            db.execute(
                """SELECT collection,required_right,receipt,action FROM operations
            WHERE app=%s AND tenant=%s AND principal=%s AND subject=%s AND id=%s""",
                (*scope(actor), params["id"]),
            ).fetchone(),
        )
    if operation in {"resolve", "search", "read"}:
        return getattr(catalog, operation)(db, actor, body)
    if not key:
        raise Failure(422, "invalid_request")
    fingerprint = digest([operation, params, body])
    owner = (*scope(actor), key)
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (digest(owner),))
    old = db.execute(
        """SELECT fingerprint,collection,required_right,receipt,action FROM operations
        WHERE app=%s AND tenant=%s AND principal=%s AND subject=%s AND key=%s""",
        owner,
    ).fetchone()
    if old:
        result = receipt(db, actor, old[1:])
        if old[0] != fingerprint:
            raise Failure(409, "key_reused")
        return result
    op = uuid4().hex
    cid = body.get("collectionId")
    right = None
    if operation == "createCollection":
        value = create(db, actor, body)
    elif operation == "setGrant":
        value = grant(db, actor, body)
    elif operation in {"setBudget", "enrich", "cancel"}:
        from . import budget

        right = "enrich" if cid else None
        value = budget.execute(db, actor, operation, body, params, op)
    elif operation == "review":
        from . import graph

        right = "review"
        cid, value = graph.review(db, actor, body)
        from . import budget

        budget.reviewed(db, actor, body)
    elif operation == "importRevision":
        right = "import"
        value = catalog.ingest(db, actor, body)
    else:
        raise Failure(422, "unsupported")
    result = {"operationId": op, "state": "confirmed", **value}
    db.execute(
        """INSERT INTO operations(id,app,tenant,principal,subject,key,fingerprint,action,collection,required_right,receipt)
        VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (op, *owner, fingerprint, operation, cid, right, Jsonb(result)),
    )
    return result
