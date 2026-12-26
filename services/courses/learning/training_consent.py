"""Explicit permission to turn the current work into training."""
from psycopg.types.json import Jsonb

from . import mastery, publication, work


def _scope(db, actor, eid, *, lock=False):
    from . import assistance, lesson_assessment, release
    from .mastery_guard import visible

    work.check(visible(actor, eid))
    e, b = mastery.binding(db, actor, eid, lock=lock)
    work.check(b["provider"] == "deeptutor" and release.deeptutor_live())
    action = b["public_state"].get("actionId")
    attempt = e["state"].get("attempt")
    work.check(e["stage"] != "paused" and not e["state"].get("meetingClosed")
               and not e["state"].get("changeBoundary") and b["status"] in {"ready", "waiting_input"}
               and action and attempt)
    a = work.active(db, e, attempt)
    manifest = publication.edition(db, actor, e["edition_id"])["manifest"]
    placement = manifest["placements"].get(a["evaluation_ref"])
    work.check(placement and placement["purpose"] == "assess" and placement["mandatory"])
    goal = manifest["goals"].get(placement["goal"])
    state = (b["snapshot"] or {}).get("state", {})
    question = b["public_state"].get("questionId")
    review = a["context"].get("reviewStep")
    if review:
        sid, step = lesson_assessment.review_step(manifest, a["evaluation_ref"])
        work.check(sid == review and step
                   and set(step["criteria"]) == set(a["criteria"])
                   and set(a["context"].get("eligibleCriteria", [])) == set(step["criteria"])
                   and all(manifest["criteria"][c]["criterion"]["revision"] == rev
                           for c, rev in a["criteria"].items()))
        valid_criteria = True
    else:
        valid_criteria = bool(goal and set(a["criteria"]) <= set(goal["criteria"]))
    work.check(goal and valid_criteria
               and assistance.goal_for(manifest, state) == placement["goal"]
               and a["context"].get("goal") == placement["goal"]
               and a["context"].get("binding") == b["id"]
               and question and a["context"].get("question") == question)
    return e, b, a, action


def view(db, actor, eid):
    try:
        _e, b, a, action = _scope(db, actor, eid)
    except Exception as exc:
        from ..contracts import Failure

        if isinstance(exc, Failure):
            return None
        raise
    old = db.execute("""SELECT decision FROM learning_mastery_training_consent
        WHERE binding=%s AND action_version=%s AND action_id=%s AND attempt=%s AND account_revision=%s""",
        (b["id"], b["action_version"], action, a["id"], actor.revision)).fetchone()
    if a["mode"] != "assessment" and a["context"].get("previousMode") != "assessment":
        return None
    return {"status": {"accept": "accepted", "decline": "declined"}[old[0]] if old else "available",
            "actionId": action, "generation": b["generation"], "version": b["action_version"]}


def allowed(db, actor, binding, attempt):
    if attempt["mode"] == "assessment":
        return False
    if attempt["context"].get("previousMode") != "assessment":
        return True
    eid = binding["enrollment"]
    _e, current, scoped, _action = _scope(db, actor, eid)
    work.check(current["id"] == binding["id"] and scoped["id"] == attempt["id"])
    return db.execute("""SELECT 1 FROM learning_mastery_training_consent
        WHERE binding=%s AND action_version=%s AND action_id=%s AND attempt=%s
        AND account_revision=%s AND decision='accept'""",
        (binding["id"], binding["action_version"], binding["public_state"].get("actionId"),
         attempt["id"], actor.revision)).fetchone() is not None


def decide(db, actor, eid, version, key, data):
    from ..storage import digest
    from . import session

    fingerprint = digest(["masteryTrainingConsent", {"id": eid}, data, version])

    def apply():
        e, b, a, action = _scope(db, actor, eid, lock=True)
        work.check(version == b["action_version"] and data["generation"] == b["generation"]
                   and data["actionId"] == action)
        old = db.execute("""SELECT decision,attempt,account_revision FROM learning_mastery_training_consent
            WHERE binding=%s AND action_version=%s AND action_id=%s""",
            (b["id"], version, action)).fetchone()
        if old:
            work.check(old[1] == a["id"])
            # Acceptance changes the conditions of this work permanently.
            work.check(old[2] != actor.revision or old[0] != "accept" or data["decision"] == "accept")
        work.check(a["mode"] == "assessment" or a["context"].get("previousMode") == "assessment")
        db.execute("""INSERT INTO learning_mastery_training_consent
            (binding,action_version,action_id,attempt,account_revision,decision) VALUES(%s,%s,%s,%s,%s,%s)
            ON CONFLICT(binding,action_version,action_id) DO UPDATE SET
                decision=EXCLUDED.decision,account_revision=EXCLUDED.account_revision""",
            (b["id"], version, action, a["id"], actor.revision, data["decision"]))
        if data["decision"] == "accept" and a["mode"] != "training":
            context = {**a["context"], "previousMode": a["mode"], "trainingConsent": action}
            db.execute("UPDATE learning_attempts SET mode='training',context=%s WHERE id=%s",
                       (Jsonb(context), a["id"]))
        if not old or old[0] != data["decision"] or old[2] != actor.revision:
            work.event(db, e, "mastery-training-consent", {"actionId": action, "decision": data["decision"],
                                                         "accountRevision": actor.revision})
        return {"resourceId": eid, "version": version, "state": "confirmed"}

    return session.receipt(db, actor, key, fingerprint, apply)
