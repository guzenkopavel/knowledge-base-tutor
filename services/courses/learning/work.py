"""Learning aggregate. All functions run inside a caller-owned transaction."""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import digest, uid
from . import contracts
from .port import Command


def one(db, statement, params):
    with db.cursor(row_factory=dict_row) as cur:
        row = cur.execute(statement, params).fetchone()
        if not row:
            raise Failure()
        return row


def owner(db, actor, eid, *, write=True):
    current = authorize(db, *actor.owner, actor.revision)
    require(current, "learn")
    return one(
        db,
        """SELECT * FROM learning_enrollments
        WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND id=%s AND activated"""
        + (" FOR UPDATE" if write else ""),
        (*actor.owner, eid),
    )


def check(condition):
    if not condition:
        raise Failure(409, "version_conflict")


def event(db, enrollment, kind, payload):
    check(not enrollment["frozen"])
    eid = enrollment["id"]
    version = enrollment["version"] + 1
    check(
        db.execute(
            """UPDATE learning_enrollments SET version=%s,stage=%s,state=%s,teacher=%s
      WHERE id=%s AND version=%s AND generation=%s""",
            (
                version,
                enrollment["stage"],
                Jsonb(enrollment["state"]),
                enrollment["teacher"],
                eid,
                version - 1,
                enrollment["generation"],
            ),
        ).rowcount
        == 1
    )
    db.execute(
        "INSERT INTO learning_events(enrollment,version,kind,payload) VALUES(%s,%s,%s,%s)",
        (eid, version, kind, Jsonb(payload)),
    )
    enrollment["version"] = version
    return version


def begin(
    db,
    enrollment,
    *,
    step,
    variant,
    revision,
    family,
    mode,
    subject,
    evaluation_ref,
    criteria,
    context,
):
    attempt = uid()
    db.execute(
        """INSERT INTO learning_attempts(id,enrollment,step,variant,variant_revision,family,
        mode,subject_type,evaluation_ref,criteria,context) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            attempt,
            enrollment["id"],
            step,
            variant,
            revision,
            family,
            mode,
            subject,
            evaluation_ref,
            Jsonb(criteria),
            Jsonb({**context, "editionId": enrollment["edition_id"]}),
        ),
    )
    return attempt


def active(db, enrollment, attempt):
    return one(
        db,
        "SELECT * FROM learning_attempts WHERE enrollment=%s AND id=%s AND NOT closed FOR UPDATE",
        (enrollment["id"], attempt),
    )


def assist(db, attempt, criteria, source):
    check(set(criteria) <= attempt["criteria"].keys())
    for key in criteria:
        shown = attempt["assistance"].setdefault(key, [])
        if source not in shown:
            shown.append(source)
    db.execute(
        "UPDATE learning_attempts SET assistance=%s WHERE id=%s",
        (Jsonb(attempt["assistance"]), attempt["id"]),
    )


def uncertain_assist(db, attempt, criteria):
    """Unclassified delivered material cannot establish independent work."""
    context = dict(attempt["context"])
    context["uncertainAssistance"] = sorted(set(context.get("uncertainAssistance", [])) | set(criteria))
    db.execute("UPDATE learning_attempts SET context=%s WHERE id=%s", (Jsonb(context), attempt["id"]))
    attempt["context"] = context


def assistance_source(db, attempt, source):
    """Retain delivery provenance without treating it as a criterion verdict."""
    context = dict(attempt["context"])
    sources = list(context.get("assistanceSources", []))
    if source in sources:
        return
    if len(sources) >= 256:
        return
    sources.append(source)
    context["assistanceSources"] = sources
    db.execute("UPDATE learning_attempts SET context=%s WHERE id=%s", (Jsonb(context), attempt["id"]))
    attempt["context"] = context


def selection(db, actor, eid, attempt_id, part, attachment_ids):
    enrollment = owner(db, actor, eid)
    attempt = active(db, enrollment, attempt_id)
    draft = one(
        db,
        "SELECT * FROM learning_work WHERE attempt=%s AND revision=%s",
        (attempt_id, attempt["work_revision"]),
    )
    if (
        part not in draft["parts"]
        or not set(attachment_ids) <= draft["attachments"].keys()
    ):
        raise Failure()
    return {
        "part": part,
        "text": draft["parts"][part],
        "base": draft["revision"],
        "attachments": {k: draft["attachments"][k] for k in attachment_ids},
    }


def propose(db, actor, eid, attempt_id, teacher, fragment, text, criteria):
    enrollment = owner(db, actor, eid)
    attempt = active(db, enrollment, attempt_id)
    check(
        enrollment["teacher"] == teacher and set(criteria) <= attempt["criteria"].keys()
    )
    edit = uid()
    db.execute(
        """INSERT INTO learning_edits(id,attempt,base,part,author,proposal,criteria)
        VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (edit, attempt_id, fragment["base"], fragment["part"], teacher, text, criteria),
    )
    return edit


def show_edit(db, actor, eid, attempt_id, edit):
    enrollment = owner(db, actor, eid)
    attempt = active(db, enrollment, attempt_id)
    check(not enrollment["frozen"] and enrollment["stage"] == "answer")
    row = one(
        db,
        "SELECT * FROM learning_edits WHERE id=%s AND attempt=%s AND author=%s FOR UPDATE",
        (edit, attempt_id, enrollment["teacher"]),
    )
    if not row["shown"]:
        db.execute("UPDATE learning_edits SET shown=now() WHERE id=%s", (edit,))
        assist(db, attempt, row["criteria"], edit)
        event(db, enrollment, "editShown", {"edit": edit})
    return {
        "base": row["base"],
        "part": row["part"],
        "proposal": row["proposal"],
        "conflict": row["base"] != attempt["work_revision"],
    }


def save(db, attempt, data):
    check(data["baseRevision"] == attempt["work_revision"])
    aid = attempt["id"]
    revision = data["baseRevision"] + 1
    for edit in data["acceptedEditIds"]:
        row = one(
            db,
            "SELECT * FROM learning_edits WHERE id=%s AND attempt=%s AND shown IS NOT NULL FOR UPDATE",
            (edit, aid),
        )
        check(
            row["base"] == revision - 1
            and not row["disposition"]
            and data["parts"].get(row["part"]) == row["proposal"]
        )
        db.execute(
            "UPDATE learning_edits SET disposition='accepted' WHERE id=%s", (edit,)
        )
    files = {uid(): item for item in data["attachments"]}
    db.execute(
        "INSERT INTO learning_work(attempt,revision,parts,attachments,input,confirmed,edits) VALUES(%s,%s,%s,%s,%s,%s,%s)",
        (
            aid,
            revision,
            Jsonb(data["parts"]),
            Jsonb(files),
            data["input"],
            data["confirmed"],
            data["acceptedEditIds"],
        ),
    )
    db.execute(
        "UPDATE learning_attempts SET work_revision=%s WHERE id=%s", (revision, aid)
    )
    return aid, revision


def submit(db, actor, enrollment, attempt, data, op):
    aid = attempt["id"]
    rev = data["workRevision"]
    check(attempt["work_revision"] == rev and enrollment["stage"] == "answer")
    draft = one(
        db, "SELECT * FROM learning_work WHERE attempt=%s AND revision=%s", (aid, rev)
    )
    check(
        draft["confirmed"]
        and sorted(data["attachmentIds"]) == sorted(draft["attachments"])
    )
    sid = uid()
    command = Command(
        schemaVersion="2",
        operationId=op,
        submissionId=sid,
        scope={
            "app": actor.app,
            "tenant": actor.tenant,
            "subject": actor.subject,
            "enrollmentId": enrollment["id"],
        },
        generation=enrollment["generation"],
        editionId=enrollment["edition_id"],
        stateVersion=enrollment["version"] + 1,
        subjectType=attempt["subject_type"],
        work=draft["parts"],
        attachmentIds=data["attachmentIds"],
        evaluationRef=attempt["evaluation_ref"],
        attempt={
            "attemptId": aid,
            "workRevision": rev,
            "stepId": attempt["step"],
            "mode": attempt["mode"],
            "variantId": attempt["variant"],
            "variantRevision": attempt["variant_revision"],
            "criteria": [
                {
                    "criterionId": k,
                    "revision": v,
                    "assistance": attempt["assistance"].get(k, []),
                }
                for k, v in attempt["criteria"].items()
            ],
        },
    )
    db.execute(
        """INSERT INTO learning_submissions(id,attempt,work_revision,operation,conditions)
        VALUES(%s,%s,%s,%s,%s)""",
        (
            sid,
            aid,
            rev,
            op,
            Jsonb(
                {
                    **attempt["context"],
                    "teacher": enrollment["teacher"],
                    "assistance": attempt["assistance"],
                    "family": attempt["family"],
                    "mode": attempt["mode"],
                }
            ),
        ),
    )
    db.execute(
        """INSERT INTO outbox_v2(operation,enrollment,command,account_revision)
        VALUES(%s,%s,%s,%s)""",
        (op, enrollment["id"], Jsonb(command.model_dump()), actor.revision),
    )
    enrollment["stage"] = "checking"
    return sid, rev


def lookup(db, actor, key):
    current = authorize(db, *actor.owner, actor.revision)
    if not set(current.grants).intersection({"learn", "publish", "review"}):
        raise Failure(403, "action_denied")
    return one(
        db,
        "SELECT receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
        (*actor.owner, key),
    )["receipt"]


def mutate(db, actor, eid, version, key, kind, data):
    enrollment = owner(db, actor, eid)
    if enrollment["executor"] == "deeptutor":
        raise Failure(409, "capability_missing")
    fingerprint = digest([eid, version, kind, data])
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s,2))",
        (digest([actor.owner, key]),),
    )
    prior = db.execute(
        "SELECT fingerprint,receipt FROM learning_operations WHERE app_id=%s AND tenant_id=%s AND subject_id=%s AND key=%s",
        (*actor.owner, key),
    ).fetchone()
    if prior:
        if prior[0] != fingerprint:
            raise Failure(409, "key_conflict")
        return prior[1]
    check(
        not enrollment["frozen"]
        and enrollment["version"] == version
        and enrollment["generation"] == data["generation"]
    )
    attempt = active(db, enrollment, data["attemptId"])
    op = uid()
    db.execute(
        """INSERT INTO learning_operations(id,app_id,tenant_id,subject_id,key,fingerprint,receipt)
       VALUES(%s,%s,%s,%s,%s,%s,'{}')""",
        (op, *actor.owner, key, fingerprint),
    )
    if kind == "save":
        check(enrollment["stage"] in {"answer", "feedback"})
        resource, revision = save(db, attempt, contracts.checked(contracts.Draft, data))
    elif kind == "submit":
        resource, revision = submit(
            db,
            actor,
            enrollment,
            attempt,
            contracts.checked(contracts.Submission, data),
            op,
        )
    else:
        raise Failure(422, "invalid_input")
    new_version = event(
        db,
        enrollment,
        kind,
        {"operationId": op, "resourceId": resource, "revision": revision},
    )
    receipt = contracts.checked(
        contracts.Receipt,
        {
            "operationId": op,
            "key": key,
            "version": new_version,
            "resourceId": resource,
            "revision": revision,
            "state": "queued" if kind == "submit" else "confirmed",
            "actions": [] if kind == "submit" else ["save", "submit"],
        },
    )
    db.execute(
        "UPDATE learning_operations SET receipt=%s WHERE id=%s", (Jsonb(receipt), op)
    )
    return receipt


def decline_edit(db, actor, eid, attempt_id, edit):
    enrollment = owner(db, actor, eid)
    active(db, enrollment, attempt_id)
    check(
        db.execute(
            """UPDATE learning_edits SET disposition='declined'
        WHERE id=%s AND attempt=%s AND shown IS NOT NULL AND disposition IS NULL""",
            (edit, attempt_id),
        ).rowcount
        == 1
    )
