"""Collection ownership is distinct from grants to use the contents."""

from .auth import Failure


def missing():
    raise Failure(404, "not_found")


def identity(ref):
    return ref["collectionId"], ref["objectId"], ref["revision"]


def collection(db, actor, cid, *, admin=False):
    lock = "FOR UPDATE" if admin else "FOR SHARE"
    row = db.execute(
        f"SELECT app,tenant,subject,visibility,policy FROM collections WHERE id=%s {lock}",
        (cid,),
    ).fetchone()
    if not row:
        missing()
    app, tenant, subject, visibility, policy = row
    if (admin or visibility != "shared") and (app, tenant) != (actor.app, actor.tenant):
        missing()
    if subject and subject != actor.subject:
        missing()
    return policy


def access(db, actor, cid, purpose, ref=None):
    policy = collection(db, actor, cid)
    oid, rev = (ref["objectId"], ref["revision"]) if ref else ("", 0)
    row = db.execute(
        """SELECT rights FROM grants WHERE collection=%s AND app=%s AND tenant=%s
        AND subject IN ('',%s) AND ((object_id='' AND revision=0) OR (object_id=%s AND revision=%s))
        ORDER BY revision DESC,subject DESC LIMIT 1""",
        (cid, actor.app, actor.tenant, actor.subject, oid, rev),
    ).fetchone()
    if not row or purpose not in row[0]:
        missing()
    return set(row[0]), policy


def create(db, actor, data):
    personal = data["visibility"] == "personal"
    if personal and not actor.subject:
        raise Failure(403, "forbidden")
    inserted = db.execute(
        """INSERT INTO collections(id,app,tenant,subject,visibility,title)
       VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
        (
            data["collectionId"],
            actor.app,
            actor.tenant,
            actor.subject if personal else "",
            data["visibility"],
            data["title"],
        ),
    )
    if not inserted.rowcount:
        collection(db, actor, data["collectionId"], admin=True)
        raise Failure(409, "stale_version")
    return {}


def grant(db, actor, data):
    cid = data["collectionId"]
    current = collection(db, actor, cid, admin=True)
    if current != data["expectedPolicyRevision"]:
        raise Failure(409, "stale_version")
    owner = db.execute(
        "SELECT app,tenant,subject,visibility FROM collections WHERE id=%s", (cid,)
    ).fetchone()
    r = data["recipient"]
    recipient = (r["application"], r["tenant"], r.get("subject", ""))
    if (owner[3] != "shared" and recipient[:2] != owner[:2]) or (
        owner[2] and owner[2] != recipient[2]
    ):
        raise Failure(403, "forbidden")
    if not db.execute(
        "SELECT 1 FROM application_tenants WHERE app_id=%s AND tenant_id=%s",
        recipient[:2],
    ).fetchone():
        missing()
    oid, rev = "", 0
    if ref := data.get("ref"):
        if (
            ref["collectionId"] != cid
            or "fragmentId" in ref
            or not db.execute(
                "SELECT 1 FROM revisions WHERE (collection,object_id,revision)=(%s,%s,%s)",
                identity(ref),
            ).fetchone()
        ):
            missing()
        oid, rev = ref["objectId"], ref["revision"]
    db.execute(
        """INSERT INTO grants VALUES (%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(collection,app,tenant,subject,object_id,revision) DO UPDATE SET rights=excluded.rights""",
        (cid, *recipient, oid, rev, data["rights"]),
    )
    db.execute("UPDATE collections SET policy=policy+1 WHERE id=%s", (cid,))
    return {"policyRevision": current + 1}
