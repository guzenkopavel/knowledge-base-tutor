"""Record delivery evidence against the current action's criteria.

An unclassified explanation can affect only the current goal. Explicit mappings
must come from a trusted, versioned server placement.
"""
from . import publication, work

# Reviewed phrases in the synthetic Library revisions. They are checked against
# the currently authorized resource before they can identify a criterion.
PHRASES = {
    ("learning-demo", "example-list", 1): {
        "visibility": "Сохранность работы и её конфиденциальность нужно проверять отдельно.",
    },
    ("learning-demo", "visibility-en", 1): {
        "visibility": "Check the title, preview and full contents separately.",
    },
    ("learning-demo", "worksheet", 1): {
        "visibility": "превью в списке последних",
        "retention": "состояние после выхода",
    },
    ("learning-demo", "preserve", 1): {
        "retention": "Как при возвращении убедиться, что владелец может продолжить свою работу?",
    },
}


def spans(db, actor, eid, text, *, edition=None):
    """Resolve exact reviewed material against current Library permissions."""
    if not isinstance(text, str):
        return None
    candidates = [(ref, phrases) for ref, phrases in PHRASES.items()
                  if any(phrase in text for phrase in phrases.values())]
    if not candidates:
        return None
    from services.knowledge_library.auth import Failure as LibraryFailure

    from ..contracts import Failure
    from .executor import gateway

    if edition is None:
        edition = work.one(db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,))["edition_id"]
    manifest = publication.edition(db, actor, edition)["manifest"]
    try:
        with gateway(actor) as lib:
            for ref, phrases in candidates:
                for p in manifest["placements"].values():
                    r = p["resource"]
                    if ((r["collectionId"], r["objectId"], r["revision"]) != ref
                            or p["purpose"] != "teach" or not p["assists"]):
                        continue
                    source = lib.read(p).get("text")
                    if not isinstance(source, str) or text.strip() != source.strip():
                        continue
                    result = dict.fromkeys(p["assists"])
                    result.update({key: (text.index(phrase), text.index(phrase) + len(phrase))
                                   for key, phrase in phrases.items()
                                   if key in result and phrase in text and source.count(phrase) == 1})
                    return result
    except (Failure, LibraryFailure, OSError):
        return None
    return None


def goal_for(manifest, state):
    active = next((m for m in state.get("map", []) if m.get("id") == state.get("active_module_id")), None)
    key = active.get("client_ref") if active else None
    return key if key in manifest["goals"] else None


def criteria_for(manifest, state):
    goal = manifest["goals"].get(goal_for(manifest, state))
    keys = goal["criteria"] if goal else manifest["criteria"]
    return {key: manifest["criteria"][key]["criterion"]["revision"] for key in keys}


def possible(db, actor, eid, attempt):
    edition = attempt["context"].get("editionId")
    if edition is None:
        edition = work.one(db, "SELECT edition_id FROM learning_enrollments WHERE id=%s", (eid,))["edition_id"]
    manifest = publication.edition(db, actor, edition)["manifest"]
    review = attempt["context"].get("reviewStep")
    if review:
        from .lesson_assessment import review_step

        placement = attempt.get("evaluation_ref")
        work.check(placement in manifest["placements"])
        sid, step = review_step(manifest, placement)
        work.check(sid == review and step
                   and manifest["placements"][placement]["goal"] == attempt["context"].get("goal")
                   and set(step["criteria"]) == set(attempt["criteria"])
                   and set(attempt["context"].get("eligibleCriteria", [])) == set(step["criteria"]))
        return set(step["criteria"])
    goal = manifest["goals"].get(attempt["context"].get("goal"))
    # Legacy work without a proven goal retains its original criterion scope.
    return set(goal["criteria"] if goal else attempt["criteria"]) & set(attempt["criteria"])


def record(db, actor, eid, attempt, fragment_id, start, end, *, text=None, complete=False, criteria=None):
    """Apply a verified delivery, preserving uncertainty for unclassified text.

    Unclassified delivery cannot prove which criterion was helped.
    An unknown delivery is represented by missing offsets and complete=False.
    """
    eligible = possible(db, actor, eid, attempt)
    if not eligible:
        return
    if criteria is None and text:
        criteria = spans(db, actor, eid, text, edition=attempt["context"].get("editionId"))
    if complete and start is None and end is None and isinstance(text, str):
        start, end = 0, len(text)
    if start is not None and end is not None:
        if end <= start:
            return
        if not isinstance(text, str) or end > len(text) or start < 0:
            work.uncertain_assist(db, attempt, eligible)
            return
        excerpt = text[start:end]
        if criteria is not None:
            # Server-authored spans identify the essential phrase for each
            # criterion. A single word can be substantive.
            confirmed, uncertain = set(), set()
            for key, span in criteria.items():
                if key not in eligible:
                    continue
                if not isinstance(span, (tuple, list)) or len(span) != 2:
                    uncertain.add(key)
                    continue
                left, right = span
                if not (type(left) is int and type(right) is int and 0 <= left < right <= len(text)):
                    uncertain.add(key)
                    continue
                if start <= left and end >= right:
                    confirmed.add(key)
                elif start < right and end > left:
                    uncertain.add(key)
            if confirmed:
                work.assist(db, attempt, confirmed, fragment_id)
            if uncertain:
                work.uncertain_assist(db, attempt, uncertain)
            return
        if not excerpt.strip():
            return
    elif complete:
        if not isinstance(text, str) or not text.strip():
            return
    else:
        work.uncertain_assist(db, attempt, eligible)
        return
    work.uncertain_assist(db, attempt, eligible)


def question_delivery(db, actor, eid, attempt, fragment, text, start, end, *, complete=False):
    """Record only the disclosed stop method in an otherwise neutral question."""
    from ..engine.deeptutor.question_scope import stop_method_spans

    if attempt["subject_type"] != "motion.v1" or "stop" not in attempt["criteria"]:
        return
    spans_ = stop_method_spans(text)
    if not spans_ or "stop" not in possible(db, actor, eid, attempt):
        return
    if complete and start is None and end is None:
        start, end = 0, len(text)
    if type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(text):
        work.uncertain_assist(db, attempt, {"stop"})
        return
    if any(start <= left and end >= right for left, right in spans_):
        work.assist(db, attempt, {"stop"}, fragment)
    elif any(start < right and end > left for left, right in spans_):
        work.uncertain_assist(db, attempt, {"stop"})


def prior_method(db, actor, eid, attempt, messages, action_id, deliveries):
    """Account for the preceding teacher turn when it cues the assessed method.

    A public message without a matching delivery receipt leaves exposure uncertain.
    Only the opening teacher turn preceding the first learner exchange is
    considered. Earlier instruction must not taint a later fresh assessment.
    """
    from ..engine.deeptutor.question_scope import stop_method_spans

    if attempt["mode"] != "assessment" or attempt["subject_type"] != "motion.v1" or "stop" not in attempt["criteria"]:
        return
    previous = next((m for m in reversed(messages) if m["role"] == "teacher" and m.get("actionId") != action_id), None)
    if not previous or not stop_method_spans(previous["text"]) or "stop" not in possible(db, actor, eid, attempt):
        return
    index = messages.index(previous)
    if any(m["role"] == "learner" for m in messages[:index]):
        return
    rows = deliveries.get(previous["id"], [])
    if not rows:
        work.uncertain_assist(db, attempt, {"stop"})
        return
    for start, end in rows:
        question_delivery(db, actor, eid, attempt, previous["id"], previous["text"], start, end,
                          complete=start is None and end is None)
