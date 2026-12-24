from . import lesson
from .catalog import validate
from .contracts import Failure
from .engine.routes import command, default, engine
from .storage import J, S, U, digest, one, uid
from .storage.commands import version


def check_manifest(s, m):
    route = engine(default())

    def run(action, payload):
        return route.execute(
            command(
                s.u,
                {"enrollmentId": "preview", "version": 0, "generation": 1},
                uid(),
                action,
                payload,
            )
        )

    caps = run("describe", {}).data.get("capabilities", [])
    errors = validate(m, caps)
    if errors:
        error = errors[0]
        raise Failure(
            422, "invalid_manifest", field=error["field"], message=error["message"]
        )
    if run("validateEdition", {"manifest": m}).state != "confirmed":
        raise Failure(409, "capability_missing")


def revision(s):
    return one(s.q(f"SELECT coalesce(max(version),0) FROM courses WHERE {S}", s.s))


def preview(s, e, op, body):
    m = body["manifest"]
    check_manifest(s, m)
    h = digest(m)
    s.q(
        "INSERT INTO drafts VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
        (*s.u, h, J(m)),
    )
    return {"digest": h, "version": revision(s)}


def publish(s, e, op, body, expected):
    h = body["digest"]
    m = one(s.q(f"SELECT manifest FROM drafts WHERE {U} AND digest=%s", (*s.u, h)))
    check_manifest(s, m)
    if digest(m) != h:
        raise Failure(409, "invalid_manifest")
    s.q("SELECT pg_advisory_xact_lock(hashtextextended(%s,1))", (digest(s.s),))
    version(revision(s), expected)
    ed = uid()
    if not s.q(
        "INSERT INTO editions VALUES(%s,%s,%s,%s,%s,%s,%s,DEFAULT) ON CONFLICT DO NOTHING",
        (*s.s, ed, m["course"], m["edition"], h, J(m)),
    ).rowcount:
        raise Failure(409, "edition_exists")
    for l in m["lessons"]:
        src = l["source"]
        s.q(
            "INSERT INTO materials VALUES (%s,%s,%s,%s,false,1,%s)",
            (*s.s, ed, src["id"], digest(src)),
        )
    s.q(
        """INSERT INTO courses VALUES (%s,%s,%s,%s,%s) ON CONFLICT (app_id,tenant_id,course)
       DO UPDATE SET edition_id=excluded.edition_id,version=excluded.version""",
        (*s.s, m["course"], ed, expected + 1),
    )
    return {"editionId": ed, "version": expected + 1}


def catalog(s):
    courses = []
    rows = s.q(
        """SELECT d.edition_id,d.manifest,e.eid FROM editions d
        LEFT JOIN enrollments e ON (d.app_id,d.tenant_id,d.edition_id)=(e.app_id,e.tenant_id,e.edition_id)
        AND e.subject_id=%s WHERE d.app_id=%s AND d.tenant_id=%s
        AND (e.eid IS NOT NULL OR EXISTS(SELECT 1 FROM courses c WHERE
        (c.app_id,c.tenant_id,c.course)=(d.app_id,d.tenant_id,d.course))) ORDER BY d.published_at DESC""",
        (s.actor.subject, *s.s),
    ).fetchall()
    for ed, m, eid in rows:
        if not s.accessible(ed):
            continue
        courses.append(
            {
                "editionId": ed,
                "course": m["course"],
                "edition": m["edition"],
                "title": m["title"],
                "requiredCapabilities": m["requiredCapabilities"],
                "enrollmentId": eid,
            }
        )
    return {"version": revision(s), "courses": courses}


def enroll(s, e, op, body):
    if body.get("edition"):
        ed = one(
            s.q(
                f"SELECT edition_id FROM editions WHERE {S} AND course=%s AND revision=%s",
                (*s.s, body["course"], body["edition"]),
            )
        )
    else:
        ed = one(
            s.q(
                f"SELECT edition_id FROM courses WHERE {S} AND course=%s",
                (*s.s, body["course"]),
            )
        )
    if not s.accessible(ed):
        raise Failure()
    s.q("SELECT pg_advisory_xact_lock(hashtextextended(%s,2))", (digest([s.u, ed]),))
    found = s.q(
        f"SELECT doc FROM enrollments WHERE {U} AND edition_id=%s", (*s.u, ed)
    ).fetchone()
    if found:
        e = found[0]
        s.q(
            "UPDATE operations SET eid=%s,generation=%s WHERE op=%s",
            (e["enrollmentId"], e["generation"], op),
        )
        return lesson.view(s, e)
    m = s.edition(ed)
    check_manifest(s, m)
    eid = uid()
    e = {
        "enrollmentId": eid,
        "editionId": ed,
        "generation": 1,
        "version": 0,
        "state": "provisioning",
        "paused": False,
    }
    s.q("INSERT INTO enrollments VALUES (%s,%s,%s,%s,%s,0,1,%s)", (*s.u, eid, ed, J(e)))
    s.q(
        "INSERT INTO bindings VALUES (%s,%s,%s,%s,1,%s,true,NULL)",
        (*s.u, eid, default()),
    )
    s.q("UPDATE operations SET eid=%s,generation=1,expected=0 WHERE op=%s", (eid, op))
    s.enqueue(op, e, "bindEnrollment", {"manifest": m})
    s.save(e, "enrolled", op)
    return lesson.view(s, e)
