"""Private explanation complaints. Decisions and credits are never modified here."""

from psycopg.rows import dict_row

from ..contracts import Failure
from ..http.auth import authorize, require
from ..storage import uid
from . import mastery, mastery_guard, work
from .presentation import safe_teacher_text

_CATEGORIES = {"fact", "delivery", "recognition", "insufficient", "other"}


def withdrawn(db, binding):
    return {row[0] for row in db.execute(
        """SELECT r.message FROM learning_explanation_reports r
        JOIN learning_explanation_resolutions s ON s.report=r.id
        WHERE r.binding=%s AND s.resolution='correct'""", (binding,),
    )}


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096:
        raise Failure(422, "invalid_input")
    return value.strip()


def _targets(binding):
    state = binding["public_state"]
    current = state.get("actionId")
    help_messages = state.get("helpMessages") or {}
    prompt = safe_teacher_text(state.get("prompt") or "").strip()
    native = (binding.get("snapshot") or {}).get("state") or {}
    text_prompt = native.get("text_prompt") or {}
    issued = {m["id"]: safe_teacher_text(m["text"]).strip() for m in state.get("messages", [])}
    turns = state.get("messageTurns") or {}
    transcript_turns = state.get("transcriptTurns") or {}

    def project(message, text):
        if message["role"] != "teacher" or not text.strip() or message["id"] == current:
            return None
        text = text.strip()
        if message.get("actionId") != current:
            return None if message["id"] == message.get("actionId") else text
        # Help is separately issued and recorded even while the question stays
        # open. A matching action alone cannot distinguish it from the question.
        help_message = help_messages.get(message["id"])
        if (isinstance(help_message, dict) and help_message.get("command")
                and safe_teacher_text(help_message.get("text")).strip() == text):
            return None if prompt and prompt in text else text
        # A completed native teacher turn can contain an explanation and a
        # separately projected text prompt for the same action. Require the
        # original public message and its recorded turn mapping, never infer
        # the distinction from wording alone.
        turn = turns.get(message["id"])
        proven = (not native.get("pending_question") and not native.get("active_action")
                  and text_prompt.get("action_id") and prompt
                  and safe_teacher_text(text_prompt.get("prompt")).strip() == prompt
                  and safe_teacher_text(text_prompt.get("turn_text")).strip() == text
                  and issued.get(message["id"]) == text
                  and turn and transcript_turns.get(turn) == message["id"])
        if not proven:
            return None
        # The native turn may embed its separate prompt inside the feedback.
        # Only the remaining explanation is offered as a complaint target.
        explanation = text.replace(prompt, "").strip() if prompt in text else text
        return explanation or None

    return {
        m["id"]: projected
        for m in mastery._transcript(state)
        if (projected := project(m, safe_teacher_text(m["text"])))
    }


def read(db, actor, enrollment):
    _e, binding = mastery.binding(db, actor, enrollment)
    visible = mastery_guard.visible(actor, enrollment)
    removed = withdrawn(db, binding["id"])
    targets = [{"id": key, "text": value} for key, value in _targets(binding).items()
               if key not in removed] if visible else []
    reports = []
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT r.*,s.resolution,s.correction,s.reason AS resolution_reason
            FROM learning_explanation_reports r
            JOIN learning_mastery_bindings b ON b.id=r.binding
            LEFT JOIN learning_explanation_resolutions s ON s.report=r.id
            WHERE b.enrollment=%s ORDER BY r.created,r.id""", (enrollment,),
        ).fetchall()
    for row in rows:
        can_read = mastery_guard.history_visible(actor, row["binding"])
        reports.append({
            "id": row["id"], "messageId": row["message"], "category": row["category"],
            "reason": row["reason"], "status": row["resolution"] or "pending",
            "revision": 2 if row["resolution"] else 1,
            "correction": row["correction"] if can_read and row["resolution"] == "correct" else None,
            "resolutionReason": row["resolution_reason"] if can_read else None,
        })
    return {"version": binding["action_version"], "targets": targets, "reports": reports}


def report(db, actor, enrollment, version, data):
    if not mastery_guard.visible(actor, enrollment):
        raise Failure(403, "action_denied")
    _, binding = mastery.binding(db, actor, enrollment, lock=True)
    work.check(version == binding["action_version"])
    message, category = data["messageId"], data["category"]
    if category not in _CATEGORIES or message not in _targets(binding):
        raise Failure(422, "invalid_input")
    reason = _text(data["reason"])
    work.check(message not in withdrawn(db, binding["id"]))
    ident = uid()
    row = db.execute(
        """INSERT INTO learning_explanation_reports(id,binding,message,category,reason,reporter)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(binding,message) DO NOTHING RETURNING id""",
        (ident, binding["id"], message, category, reason, actor.subject),
    ).fetchone()
    work.check(row is not None)
    return {"resourceId": ident, "version": version}


def reviews(db, actor):
    require(authorize(db, *actor.owner, actor.revision), "review")
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            """SELECT r.id,r.message,r.category,r.reason,b.enrollment,s.resolution
            FROM learning_explanation_reports r JOIN learning_mastery_bindings b ON b.id=r.binding
            JOIN learning_enrollments e ON e.id=b.enrollment
            LEFT JOIN learning_explanation_resolutions s ON s.report=r.id
            WHERE (e.app_id,e.tenant_id,e.teacher)=(%s,%s,%s) AND e.subject_id<>%s
            AND e.activated ORDER BY r.created,r.id""", (*actor.scope, actor.subject, actor.subject),
        ).fetchall()
    # The reviewer receives the complaint only. The source lesson and learner's
    # other messages remain private and subject to their own Library grants.
    return {"reports": [{
        "id": r["id"], "enrollmentId": r["enrollment"], "messageId": r["message"],
        "category": r["category"], "reason": r["reason"], "status": r["resolution"] or "pending",
        "revision": 2 if r["resolution"] else 1, "correction": None, "resolutionReason": None,
    } for r in rows]}


def resolve(db, actor, ident, version, data):
    require(authorize(db, *actor.owner, actor.revision), "review")
    row = work.one(db,
        """SELECT r.id,e.subject_id FROM learning_explanation_reports r
        JOIN learning_mastery_bindings b ON b.id=r.binding
        JOIN learning_enrollments e ON e.id=b.enrollment
        WHERE r.id=%s AND (e.app_id,e.tenant_id,e.teacher)=(%s,%s,%s)
        AND e.activated FOR UPDATE OF r""", (ident, *actor.scope, actor.subject))
    work.check(row["subject_id"] != actor.subject and version == 1)
    work.check(not db.execute(
        "SELECT 1 FROM learning_explanation_resolutions WHERE report=%s", (ident,),
    ).fetchone())
    resolution = data["resolution"]
    if resolution not in {"correct", "dismiss"}:
        raise Failure(422, "invalid_input")
    correction = _text(data["correction"]) if resolution == "correct" else ""
    if correction and safe_teacher_text(correction) != correction:
        raise Failure(422, "invalid_input")
    reason = _text(data["reason"])
    db.execute(
        """INSERT INTO learning_explanation_resolutions(report,reviewer,resolution,correction,reason)
        VALUES(%s,%s,%s,%s,%s)""", (ident, actor.subject, resolution, correction, reason),
    )
    return {"resourceId": ident, "version": 2}
