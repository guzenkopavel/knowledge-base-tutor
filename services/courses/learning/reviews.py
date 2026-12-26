"""Review is a proposal until the owner confirms the assigned reviewer's decision."""

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from . import assessment, work
from .port import Observation
from .work import check, one


def _parts(db, attempt, revision, learner):
    """Attribute the exact submitted revision, carrying forward unchanged edits."""
    authors, previous = {}, {}
    rows = db.execute(
        """SELECT revision,parts,edits FROM learning_work
        WHERE attempt=%s AND revision<=%s ORDER BY revision""",
        (attempt, revision),
    ).fetchall()
    for _rev, values, edits in rows:
        for part, text in values.items():
            if previous.get(part) != text:
                authors[part] = ("learner", learner, None)
        if edits:
            for ident, part, author, proposal in db.execute(
                """SELECT id,part,author,proposal FROM learning_edits
                WHERE attempt=%s AND id=ANY(%s) AND disposition='accepted'""",
                (attempt, edits),
            ):
                if values.get(part) == proposal:
                    authors[part] = ("teacher", author, ident)
        previous = values
    from . import presentation_work

    transfers = presentation_work.read(db, attempt, revision)["transfers"]
    for transfer in transfers:
        part = transfer["partId"]
        previous[part] = "\n".join(filter(None, [
            previous.get(part), "Выбранный участок. " + transfer["label"]
        ]))
        authors.setdefault(part, ("learner", learner, None))
    return [
        {"id": part, "text": text, "author": authors[part][0], "authorId": authors[part][1], "editId": authors[part][2]}
        for part, text in previous.items()
    ]


def _history(db, observation):
    return [
        {"revision": rev, "status": status, "level": decision["level"], "reason": reason, "created": created.isoformat()}
        for rev, status, decision, reason, created in db.execute(
            """SELECT revision,status,decision,reason,created FROM decision_revisions
            WHERE observation=%s ORDER BY revision""", (observation,)
        )
    ]


def records(db, actor):
    reviewer = "review" in actor.grants and "learn" not in actor.grants
    require(
        authorize(db, *actor.owner, actor.revision), "review" if reviewer else "learn"
    )
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT e.id,e.version,a.variant,s.id AS submission,s.work_revision,w.parts,w.attachments,w.input,
            w.edits,d.status,d.reason,d.decision,d.revision,coalesce(f.included,false) AS included,
            r.request,r.clarification,r.proposal,r.reviewer,s.conditions->>'teacher' AS teacher,
            coalesce(ed.manifest,pr.manifest,pe.manifest) AS manifest,
            o.id AS observation,a.id AS attempt,e.subject_id,e.app_id,e.tenant_id,
            j.input AS review_input
        FROM learning_enrollments e JOIN learning_attempts a ON a.enrollment=e.id
        LEFT JOIN learning_editions ed ON (ed.app_id,ed.tenant_id,ed.id)=
            (e.app_id,e.tenant_id,coalesce(a.context->>'editionId',e.edition_id))
        LEFT JOIN learning_previews pr ON (pr.app_id,pr.tenant_id,pr.subject_id,pr.id)=
            (e.app_id,e.tenant_id,e.subject_id,coalesce(a.context->>'editionId',e.edition_id))
        LEFT JOIN learning_personal_editions pe ON (pe.app_id,pe.tenant_id,pe.subject_id,pe.id)=
            (e.app_id,e.tenant_id,e.subject_id,coalesce(a.context->>'editionId',e.edition_id))
        JOIN learning_submissions s ON s.attempt=a.id JOIN learning_work w ON (w.attempt,w.revision)=(a.id,s.work_revision)
        JOIN learning_observations o ON o.submission=s.id
        LEFT JOIN LATERAL (SELECT input FROM learning_review_jobs WHERE submission=s.id
            ORDER BY created DESC,id DESC LIMIT 1) j ON true
        JOIN LATERAL (SELECT * FROM decision_revisions WHERE observation=o.id ORDER BY revision DESC LIMIT 1) d ON true
        LEFT JOIN learning_appeals r ON r.observation=o.id AND r.revision=d.revision
        LEFT JOIN learning_portfolio f ON f.submission=s.id
        WHERE e.app_id=%s AND e.tenant_id=%s AND e.activated AND
            ((NOT %s AND e.subject_id=%s) OR (%s AND s.conditions->>'teacher'=%s AND d.status='disputed'))
        ORDER BY s.created DESC,o.criterion""",
            (*actor.scope, reviewer, actor.subject, reviewer, actor.subject),
        ).fetchall()
    result, authors = {}, {}
    for row in rows:
        item = row["decision"]
        key = row["submission"]
        if key not in result:
            from . import meeting_review

            verdict = None
            snapshot = row["review_input"]
            if snapshot:
                try:
                    learner = authorize(db, row["app_id"], row["tenant_id"], row["subject_id"],
                                        snapshot["conditions"].get("accountRevision"))
                    require(learner, "learn")
                    verdict = meeting_review.visible_native_verdict(db, learner, snapshot)
                except (Failure, KeyError):
                    pass
            parts = _parts(db, row["attempt"], row["work_revision"], row["subject_id"])
            for index, part in enumerate(parts, 1):
                criterion = (row["manifest"] or {}).get("criteria", {}).get(
                    part["id"].removeprefix("criterion:"), {})
                part["label"] = criterion.get("action") or f"Часть {index}"
            authors[key] = {p["id"]: p["author"] for p in parts}
            result[key] = {
                "enrollmentId": row["id"],
                "version": row["version"],
                "submissionId": key,
                "variant": row["variant"],
                "workRevision": row["work_revision"],
                "included": row["included"] and not reviewer,
                "input": row["input"],
                "attachments": [] if reviewer else list(row["attachments"].values()),
                "decisions": [],
                "nativeVerdict": verdict,
                "parts": [] if reviewer else parts,
            }
        entry = result[key]
        if row["status"] in {"revoked", "superseded"}:
            entry["nativeVerdict"] = None
        proposal = row["proposal"] if row["reviewer"] == row["teacher"] else None
        can_clarify = False
        if not reviewer and row["status"] == "current" and item.get("uncertain"):
            try:
                can_clarify = bool(meeting_review.clarification_source(db, key, item["criterionId"], item))
            except (Failure, KeyError):
                pass
        entry["decisions"].append(
            {
                "criterionId": item["criterionId"],
                "part": item["part"],
                "text": row["parts"].get(item["part"], ""),
                "assisted": item["assistance"],
                "collaborative": authors[key].get(item["part"]) == "teacher",
                "status": row["status"],
                "revision": row["revision"],
                "level": item["level"],
                "reason": row["reason"],
                "request": row["request"],
                "clarification": (row["clarification"] or {}).get("text"),
                "canClarify": can_clarify,
                "recommendation": proposal["reason"] if proposal else None,
                "resolution": proposal["resolution"] if proposal else None,
                "levelProposed": proposal.get("correctedLevel") if proposal else None,
                "history": [] if reviewer else _history(db, row["observation"]),
            }
        )
    return {"reviewer": reviewer, "items": list(result.values())}


def apply(db, actor, eid, version, action, data):
    sid = data["submissionId"]
    if action == "review":
        require(authorize(db, *actor.owner, actor.revision), "review")
        e = one(
            db,
            """SELECT e.* FROM learning_enrollments e JOIN learning_attempts a ON a.enrollment=e.id
            JOIN learning_submissions s ON s.attempt=a.id
            WHERE e.app_id=%s AND e.tenant_id=%s AND e.activated AND s.conditions->>'teacher'=%s
            AND e.id=%s AND s.id=%s FOR UPDATE OF e""",
            (*actor.scope, actor.subject, eid, sid),
        )
    else:
        e = work.owner(db, actor, eid)
    detached = e["executor"] == "deeptutor"
    check(e["version"] == version and not e["frozen"] and (detached or e["stage"] != "checking"))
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
        return {"resourceId": sid, "version": version if detached else work.event(db, e, action, data)}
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
        clarification = data.get("clarification")
        if clarification is not None:
            from .meeting_review import clarification_source

            if (clarification.get("confirmed") is not True
                    or not clarification.get("text", "").strip()
                    or not clarification_source(db, sid, criterion, row["decision"])):
                raise Failure(422, "invalid_input")
            clarification = {"text": clarification["text"].strip(), "confirmed": True,
                             "author": actor.subject}
        db.execute(
            """INSERT INTO decision_revisions(observation,revision,decision,status,reason)
            VALUES(%s,%s,%s,'disputed',%s)""",
            (oid, expected + 1, Jsonb(row["decision"]), row["decision"]["reason"]),
        )
        db.execute(
            "INSERT INTO learning_appeals(observation,revision,request,clarification) VALUES(%s,%s,%s,%s)",
            (oid, expected + 1, data["reason"], Jsonb(clarification) if clarification else None),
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
        assigned = reviewer_for(db, eid, sid)
        check(proposal and appeal["reviewer"] == assigned)
        reviewer = authorize(
            db, *actor.scope, assigned, appeal["reviewer_revision"]
        )
        correction = None
        if proposal["resolution"] != "revoke":
            decision = row["decision"] | {"reason": proposal["reason"]}
            if proposal["resolution"] == "reassess":
                decision["level"] = proposal["correctedLevel"]
                # revise permits this only with independently verified evidence
                # that the sole uncertainty was a native disagreement.
                decision["uncertain"] = False
                if appeal["clarification"]:
                    decision["reason"] = "После уточнения ученика. " + proposal["reason"]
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
            clarification=appeal["clarification"] if proposal["resolution"] == "reassess" else None,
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
        return {"resourceId": oid, "version": version if detached else version + 1, "revision": new}
    else:
        raise Failure()
    return {
        "resourceId": oid,
        "version": version if detached else work.event(
            db, e, action, {"observation": oid, "revision": expected}
        ),
    }


def reviewer_for(db, eid, sid):
    return one(
        db,
        """SELECT s.conditions->>'teacher' AS teacher FROM learning_submissions s
        JOIN learning_attempts a ON a.id=s.attempt WHERE a.enrollment=%s AND s.id=%s""",
        (eid, sid),
    )["teacher"]
