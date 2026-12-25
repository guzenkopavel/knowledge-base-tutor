"""Review is a proposal until the owner confirms the assigned reviewer's decision."""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from . import assessment, work
from .port import Observation
from .work import check, one


def records(db, actor):
    reviewer = "review" in actor.grants and "learn" not in actor.grants
    require(
        authorize(db, *actor.owner, actor.revision), "review" if reviewer else "learn"
    )
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT e.id,e.version,a.variant,s.id AS submission,s.work_revision,w.parts,w.attachments,w.input,
            w.edits,d.status,d.reason,d.decision,d.revision,coalesce(f.included,false) AS included,
            r.request,r.proposal,r.reviewer,e.teacher,
            array(SELECT part FROM learning_edits WHERE id=ANY(w.edits) AND attempt=a.id) AS collaborative
        FROM learning_enrollments e JOIN learning_attempts a ON a.enrollment=e.id
        JOIN learning_submissions s ON s.attempt=a.id JOIN learning_work w ON (w.attempt,w.revision)=(a.id,s.work_revision)
        JOIN learning_observations o ON o.submission=s.id
        JOIN LATERAL (SELECT * FROM decision_revisions WHERE observation=o.id ORDER BY revision DESC LIMIT 1) d ON true
        LEFT JOIN learning_appeals r ON r.observation=o.id AND r.revision=d.revision
        LEFT JOIN learning_portfolio f ON f.submission=s.id
        WHERE e.app_id=%s AND e.tenant_id=%s AND
            ((NOT %s AND e.subject_id=%s) OR (%s AND e.teacher=%s AND d.status='disputed'))
        ORDER BY s.created DESC,o.criterion""",
            (*actor.scope, reviewer, actor.subject, reviewer, actor.subject),
        ).fetchall()
    result = {}
    for row in rows:
        item = row["decision"]
        key = row["submission"]
        entry = result.setdefault(
            key,
            dict(
                enrollmentId=row["id"],
                version=row["version"],
                submissionId=key,
                variant=row["variant"],
                workRevision=row["work_revision"],
                included=row["included"] and not reviewer,
                input=row["input"],
                attachments=[] if reviewer else list(row["attachments"].values()),
                decisions=[],
            ),
        )
        proposal = row["proposal"] if row["reviewer"] == row["teacher"] else None
        entry["decisions"].append(
            dict(
                criterionId=item["criterionId"],
                part=item["part"],
                text=row["parts"].get(item["part"], ""),
                assisted=item["assistance"],
                collaborative=item["part"] in row["collaborative"],
                status=row["status"],
                revision=row["revision"],
                level=item["level"],
                reason=row["reason"],
                request=row["request"],
                recommendation=proposal["reason"] if proposal else None,
                resolution=proposal["resolution"] if proposal else None,
                levelProposed=proposal.get("correctedLevel") if proposal else None,
            )
        )
    return {"reviewer": reviewer, "items": list(result.values())}


def apply(db, actor, eid, version, action, data):
    if action == "review":
        require(authorize(db, *actor.owner, actor.revision), "review")
        e = one(
            db,
            "SELECT * FROM learning_enrollments WHERE app_id=%s AND tenant_id=%s AND teacher=%s AND id=%s FOR UPDATE",
            (*actor.scope, actor.subject, eid),
        )
    else:
        e = work.owner(db, actor, eid)
    check(e["version"] == version and not e["frozen"] and e["stage"] != "checking")
    sid = data["submissionId"]
    expected = data["decisionRevision"]
    if action == "portfolio":
        row = one(
            db,
            """SELECT max(d.revision) AS latest FROM learning_observations o JOIN decision_revisions d ON d.observation=o.id
        JOIN learning_submissions s ON s.id=o.submission JOIN learning_attempts a ON a.id=s.attempt
        WHERE a.enrollment=%s AND s.id=%s GROUP BY s.id""",
            (eid, sid),
        )
        check(row["latest"] == expected)
        db.execute(
            """INSERT INTO learning_portfolio(submission,included) VALUES(%s,%s)
            ON CONFLICT(submission) DO UPDATE SET included=excluded.included,changed=now()""",
            (sid, data["include"]),
        )
        return {"resourceId": sid, "version": work.event(db, e, action, data)}
    criterion = data["criterionId"]
    row = one(
        db,
        """SELECT o.id,d.revision,d.status,d.decision FROM learning_observations o JOIN decision_revisions d ON d.observation=o.id
        JOIN learning_submissions s ON s.id=o.submission JOIN learning_attempts a ON a.id=s.attempt
        WHERE a.enrollment=%s AND s.id=%s AND o.criterion=%s ORDER BY d.revision DESC LIMIT 1 FOR UPDATE OF o""",
        (eid, sid, criterion),
    )
    check(row["revision"] == expected)
    oid = row["id"]
    if action == "appeal":
        check(row["status"] == "current")
        if not data["reason"].strip():
            raise Failure(422, "invalid_input")
        db.execute(
            """INSERT INTO decision_revisions(observation,revision,decision,status,reason)
            VALUES(%s,%s,%s,'disputed',%s)""",
            (oid, expected + 1, Jsonb(row["decision"]), row["decision"]["reason"]),
        )
        db.execute(
            "INSERT INTO learning_appeals(observation,revision,request) VALUES(%s,%s,%s)",
            (oid, expected + 1, data["reason"]),
        )
        db.execute(
            "UPDATE learning_credits SET stale=true WHERE observation=%s", (oid,)
        )
    elif action == "review":
        check(row["status"] == "disputed")
        if not data["reason"].strip() or (data["resolution"] == "reassess") != bool(
            data.get("correctedLevel")
        ):
            raise Failure(422, "invalid_input")
        check(
            db.execute(
                """UPDATE learning_appeals SET reviewer=%s,reviewer_revision=%s,proposal=%s
            WHERE observation=%s AND revision=%s AND confirmed_at IS NULL AND
            (proposal IS NULL OR reviewer<>%s OR reviewer_revision<>%s)""",
                (
                    actor.subject,
                    actor.revision,
                    Jsonb(data),
                    oid,
                    expected,
                    actor.subject,
                    actor.revision,
                ),
            ).rowcount
            == 1
        )
    elif action == "confirmReview":
        check(row["status"] == "disputed")
        appeal = one(
            db,
            "SELECT * FROM learning_appeals WHERE observation=%s AND revision=%s AND confirmed_at IS NULL FOR UPDATE",
            (oid, expected),
        )
        proposal = appeal["proposal"]
        check(proposal and appeal["reviewer"] == e["teacher"])
        reviewer = authorize(
            db, *actor.scope, e["teacher"], appeal["reviewer_revision"]
        )
        correction = None
        if proposal["resolution"] != "revoke":
            decision = row["decision"] | {"reason": proposal["reason"]}
            if proposal["resolution"] == "reassess":
                decision["level"] = proposal["correctedLevel"]
            correction = Observation.model_validate(decision)
        new = assessment.revise(
            db,
            reviewer,
            eid,
            sid,
            criterion,
            expected,
            proposal["reason"],
            correction=correction,
        )
        db.execute(
            "UPDATE learning_appeals SET confirmed_at=now() WHERE observation=%s AND revision=%s",
            (oid, expected),
        )
        if correction and correction.level == "complete" and not correction.assistance:
            db.execute(
                """INSERT INTO learning_credits(observation,revision,enrollment,criterion)
              SELECT DISTINCT observation,%s,enrollment,criterion FROM learning_credits WHERE observation=%s AND revision=%s ON CONFLICT DO NOTHING""",
                (new, oid, expected - 1),
            )
        return {"resourceId": oid, "version": version + 1, "revision": new}
    else:
        raise Failure()
    return {
        "resourceId": oid,
        "version": work.event(
            db, e, action, {"observation": oid, "revision": expected}
        ),
    }
