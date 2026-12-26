"""Private, durable binding for native DeepTutor Mastery sessions.

The journal is owned by Courses. Native IDs, answer keys and tool payloads never
cross this boundary. A sent operation is never automatically submitted again.
"""

import atexit
import fcntl
import hashlib
import json
import os
import re
import subprocess
import threading
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from math import isfinite
from pathlib import Path

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .guard import GuardDenied
from .mastery_gateway import mastery_gateway, valid_teaching_language
from .runtime import runtime

REVISION = "37d9d984683e014a17c01751baf391dbe2933eec"
_GUARD = threading.Lock()
_LOCKS = {}
_LIVE = {}
_NAMESPACES = {}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _answer_status(status, state, operation):
    """A completed tutor turn is not a receipt for a graded card."""
    question = (operation or {}).get("answer_question")
    if status not in {"ready", "waiting_input"} or not question:
        return status
    questions = (operation or {}).get("answer_questions") or [question]
    if all(any(a.get("question_id") == q and a.get("voided") is False
               and (a.get("result") in {"correct", "incorrect", "partial"}
                    or a.get("result") is None and type(a.get("correct")) is bool)
               for a in state.get("attempts", [])) for q in questions):
        return status
    return "requires_review"


def _answer_transition(binding, command_id, operation, data, state, events):
    """Prove the native grade advanced the path, using the committed event chain.

    Only the simple, complete native answer transition is supported. Other
    revisions require review. No payload text or reference answer is exported.
    """
    end = state.get("path_revision")
    question = operation.get("answer_question")
    turn = operation.get("turn_id")
    if (type(end) is not int or end < 2 or not question or not turn or not command_id
        or (data.get("terminal") or {}).get("turn_id") != turn
        or (data.get("terminal") or {}).get("status") != "completed"):
        return None
    start = end - 2
    if (len(events) != 4 or any(e.get("path_id") != data.get("path_id")
        or e.get("session_id") != data.get("session_id") or e.get("turn_id") != turn
        for e in events)):
        return None
    by_type = {e.get("event_type"): e for e in events}
    if set(by_type) != {"interaction.answered", "attempt.recorded", "evidence.recorded",
                        "interaction.graded"}:
        return None
    answered = by_type["interaction.answered"]
    attempt = by_type["attempt.recorded"]
    if (answered.get("revision") != start + 1 or any(e.get("revision") != end
        for e in events if e is not answered)):
        return None
    native_question = (answered.get("payload") or {}).get("interaction_id")
    native_point = (attempt.get("payload") or {}).get("knowledge_point_id")
    if (not isinstance(native_question, str) or not isinstance(native_point, str)
        or (attempt.get("payload") or {}).get("interaction_id") != native_question
        or _id(binding, "question", native_question) != question
        or any((by_type[t].get("payload") or {}).get("knowledge_point_id") != native_point
               for t in ("evidence.recorded", "interaction.graded"))):
        return None
    point = _id(binding, "point", native_point)
    matches = [a for a in state.get("attempts", []) if a.get("question_id") == question
               and a.get("knowledge_point_id") == point and a.get("voided") is False
               and a.get("result") in {"correct", "incorrect", "partial"}]
    graded = by_type["interaction.graded"].get("payload") or {}
    evidence = by_type["evidence.recorded"].get("payload") or {}
    recorded = attempt.get("payload") or {}
    verdict = matches[0]["result"] if len(matches) == 1 else None
    event_correct = {"correct": True, "incorrect": False, "partial": None}.get(verdict)
    attempt_correct = {"correct": True, "incorrect": False, "partial": False}.get(verdict)
    if (len(matches) != 1 or graded.get("final") is not True
        or graded.get("needs_clarification") is not False
        or graded.get("result") != matches[0]["result"]
        or evidence.get("result") != matches[0]["result"]
        or "is_correct" not in graded or "is_correct" not in recorded
        or "correct" not in matches[0]
        or graded["is_correct"] is not event_correct
        or recorded["is_correct"] is not event_correct
        or matches[0]["correct"] is not attempt_correct):
        return None
    return {"command_id": command_id, "question_id": question, "point_id": point,
            "from_revision": start, "to_revision": end}


def _answer_event(binding, operation, event):
    """Extract only a matching native grade/clarification receipt, never its text."""
    if not operation or not operation.get("answer_question") or event.get("type") != "tool_result":
        return None
    metadata = (event.get("metadata") or {}).get("tool_metadata") or {}
    grade = metadata.get("mastery_grade") or {}
    rejected = metadata.get("mastery_answer_rejected") or {}
    native_id = grade.get("question_id") or rejected.get("question_id")
    if (not isinstance(native_id, str) or not native_id
        or _id(binding, "question", native_id) != operation["answer_question"]):
        return None
    if rejected:
        return "rejected"
    result = grade.get("result") or {}
    if result.get("final") is False and result.get("needs_clarification") is True:
        return "clarification"
    return None


def _state_digest(state):
    # Dialogue text is not evidence of a changed learning action.
    return _digest({key: state.get(key) for key in (
        "path_revision", "map", "pending_question", "active_action", "attempts",
        "active_module_id", "active_point_id")})


def _native_schedule(binding, topic, point_ids, module_ids):
    """Project next and reviews from the same native topic read, including clock changes."""
    step = topic.get("next") or {}
    action = step.get("action")
    if action not in {"answer_pending", "review", "probe", "teach", "practice", "assess", "complete"}:
        raise RuntimeError("mastery_schedule_invalid")
    point = step.get("knowledge_point_id") or None
    module = step.get("module_id") or None
    if (point and point not in point_ids) or (module and module not in module_ids):
        raise RuntimeError("mastery_schedule_mismatch")
    reviews = []
    for review in topic.get("reviews", []):
        if not isinstance(review, dict):
            raise TypeError("mastery_schedule_invalid")
        rid, pid, due_at, due = (review.get(k) for k in ("id", "knowledge_point_id", "due_at", "due"))
        if (not isinstance(rid, str) or not rid or pid not in point_ids
            or type(due_at) not in (int, float) or not isfinite(due_at)
            or not 0 <= due_at <= 253402300799 or type(due) is not bool):
            raise RuntimeError("mastery_schedule_invalid")
        reviews.append({"id": _id(binding, "review", rid), "point_id": _id(binding, "point", pid),
                        "due_at": datetime.fromtimestamp(due_at, UTC).isoformat(), "due": due})
    return {"next": {"action": action, "point_id": _id(binding, "point", point) if point else None,
                     "module_id": _id(binding, "module", module) if module else None},
            "reviews": reviews}


def _confirmed_question_scope(current, path_id, question_id, issued, points):
    """Bind a native receipt to the pending question on this exact path and point."""
    step = current.get("next") or {}
    pending = step.get("pending_question") or {}
    return bool(current.get("path_id") == path_id and issued and issued in points
                and pending.get("question_id") == question_id
                and step.get("knowledge_point_id") == issued)


def _assessment_guidance(value):
    """Validate the bounded Courses projection. It contains no answer keys or work."""
    ident = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
    reasons = {"unobserved", "incorrect", "partial", "missing_unit", "assisted", "uncertain", "expired", "revoked", "unmapped"}
    try:
        required = {"revision", "openCriteria", "confirmedCriteria", "repeatRecommendations"}
        navigation = {"eligibleGoals", "confirmedGoals"}
        if (not isinstance(value, dict) or not required <= set(value)
            or set(value) - required not in (set(), navigation)
            or not isinstance(value["revision"], str) or not re.fullmatch(r"[0-9a-f]{64}", value["revision"])
            or any(not isinstance(value[k], list) or len(value[k]) > 100
                   for k in ("openCriteria", "confirmedCriteria", "repeatRecommendations"))):
            raise ValueError
        opened, confirmed, repeats = set(), set(), set()
        for entry in value["openCriteria"]:
            if (not isinstance(entry, dict) or set(entry) != {
                "criterionId", "action", "reasonCode", "assistancePolicy"}
                or not isinstance(entry["criterionId"], str) or not ident.fullmatch(entry["criterionId"])
                or entry["criterionId"] in opened or not isinstance(entry["action"], str)
                or not 1 <= len(entry["action"]) <= 500 or any(ord(c) < 32 for c in entry["action"])
                or entry["reasonCode"] not in reasons
                or entry["assistancePolicy"] not in {"unassisted", "allowed"}):
                raise ValueError
            opened.add(entry["criterionId"])
        for criterion in value["confirmedCriteria"]:
            if not isinstance(criterion, str) or not ident.fullmatch(criterion) or criterion in confirmed | opened:
                raise ValueError
            confirmed.add(criterion)
        for entry in value["repeatRecommendations"]:
            if (not isinstance(entry, dict) or set(entry) != {"criterionId", "dueAt"}
                or not isinstance(entry["criterionId"], str) or entry["criterionId"] not in opened | confirmed
                or entry["criterionId"] in repeats or not isinstance(entry["dueAt"], str)):
                raise ValueError
            due = datetime.fromisoformat(entry["dueAt"])
            if due.tzinfo is None or due.utcoffset().total_seconds() != 0:
                raise ValueError
            repeats.add(entry["criterionId"])
        if navigation <= value.keys():
            if any(not isinstance(value[k], list) or len(value[k]) > 100 for k in navigation):
                raise ValueError
            done, goals = set(), set()
            for goal in value["confirmedGoals"]:
                if not isinstance(goal, str) or not ident.fullmatch(goal) or goal in done:
                    raise ValueError
                done.add(goal)
            for entry in value["eligibleGoals"]:
                if (not isinstance(entry, dict) or set(entry) != {"goalId", "criteria", "prerequisites"}
                    or not isinstance(entry["goalId"], str) or not ident.fullmatch(entry["goalId"])
                    or entry["goalId"] in goals):
                    raise ValueError
                for key, allowed in (("criteria", opened | confirmed), ("prerequisites", done)):
                    items = entry[key]
                    if (not isinstance(items, list) or len(items) > 100
                        or any(not isinstance(i, str) or i not in allowed for i in items)
                        or len(set(items)) != len(items)):
                        raise ValueError
                if not entry["criteria"]:
                    raise ValueError
                goals.add(entry["goalId"])
    except (ValueError, TypeError, OverflowError) as exc:
        raise MasteryRejected("invalid_assessment_guidance") from exc
    return value


def _terminal(event, previous=None):
    metadata = event.get("metadata") or {}
    status = metadata.get("status")
    if event["type"] == "error":
        return "failing" if metadata.get("turn_terminal") and status == "failed" else None
    if event["type"] == "done":
        if previous and previous.get("status") in {"failing", "failed"}:
            return "failed"
        return "completed" if status == "completed" else "failed" if status == "failed" else "unknown"
    return None


def _visible_events(binding, data):
    commands = data["commands"]
    legacy = data.get("current_command") if _legacy_uncertain(data) else None
    allowed = {_id(binding, "command", k) for k, c in commands.items()
               if k != legacy and c.get("status") in {"ready", "waiting_input"}}
    turns = {_id(binding, "turn", c["turn_id"]) for k, c in commands.items()
             if k != legacy and c.get("turn_id") and c.get("status") in {"ready", "waiting_input"}}
    uncertain = {_id(binding, "turn", c["turn_id"]) for c in commands.values()
                 if c.get("turn_id") and c.get("status") not in {"ready", "waiting_input"}}
    if legacy and commands[legacy].get("turn_id"):
        uncertain.add(_id(binding, "turn", commands[legacy]["turn_id"]))
    events = []
    for event in data["events"]:
        if event["type"] not in {"content", "ask_user"}:
            events.append(event)
            continue
        payload = event["data"]
        command = payload.get("command_id")
        if (command in allowed if command else payload.get("turn_id") in turns - uncertain):
            events.append({**event, "data": dict(payload)})
    return _project_display_claims(events, data.get("teaching_language", "ru"))


def _project_display_claims(events, language):
    """Check complete public turns, including text split across stream events."""
    from .display_claims import display_claim_projection

    groups = {}
    for i, event in enumerate(events):
        payload = event["data"]
        if event["type"] == "content":
            key = (payload.get("turn_id"), payload.get("command_id"))
            groups.setdefault(key, []).append(i)
    omitted = set()
    for indices in groups.values():
        payloads = [events[i]["data"] for i in indices]
        # Only a receipt present throughout the claim's stream is safe to use.
        # Historical events without a receipt remain unconfirmed on read.
        receipts = payloads[0].get("display_receipts", [])
        receipts = [r for r in receipts if all(r in p.get("display_receipts", []) for p in payloads)]
        original = "".join(p.get("text", "") for p in payloads)
        projected = display_claim_projection(original, receipts, language)
        if projected != original:
            events[indices[0]]["data"]["text"] = projected
            omitted.update(indices[1:])
    result = []
    for i, event in enumerate(events):
        if i in omitted:
            continue
        payload = {k: v for k, v in event["data"].items()
                   if k not in {"command_id", "display_receipts", "display_projection"}}
        if event["type"] == "content":
            # Internal provider metadata. Courses may retain this marker to
            # avoid projecting the same checked message a second time.
            payload["display_checked"] = True
        result.append({**event, "data": payload})
    return result


def _legacy_uncertain(data):
    """A historical ready receipt without a matching completed terminal is unsafe."""
    command = data.get("commands", {}).get(data.get("current_command"))
    if not command or command.get("status") != "ready":
        return False
    terminal = data.get("terminal") or {}
    return (not command.get("turn_id") or terminal.get("turn_id") != command["turn_id"]
            or terminal.get("status") != "completed")


def _name_session(adapter, binding, session_id):
    """Avoid the native post-DONE model call that titles a new conversation."""
    api = _LIVE[str(adapter.root / _digest(binding))][1][0]
    try:
        response = api.patch(api.base_url.copy_with(path="/api/sessions/" + session_id),
                             json={"title": "Persea lesson"})
        return response.is_success
    except httpx.HTTPError:
        return False


def _learner_context(topic):
    context = topic.get("learner_context") or {}
    if not isinstance(context, dict) or len(json.dumps(context, ensure_ascii=False).encode()) > 8000:
        raise MasteryRejected("invalid_learner_context")
    return {k: context[k] for k in ("goal", "platform", "deadline", "windows", "languages",
        "preparation", "context", "presentation", "weeklyMinutes", "sessionsPerWeek", "school")
        if k in context}


def _id(binding, kind, value):
    namespace = _NAMESPACES.get(binding, binding) if kind in {
        "point", "module", "question", "card", "review"
    } else binding
    return uuid.uuid5(uuid.NAMESPACE_URL, _digest([namespace, kind, value])).hex


def _save(path, value):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as f:
        os.chmod(tmp, 0o600)
        json.dump(value, f, ensure_ascii=False, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _pin():
    root = Path(os.environ.get("COURSES_DEEPTUTOR_ROOT", Path.home() / ".local/share/persea-deeptutor"))
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(root / "src"), *args], capture_output=True, text=True, check=True
        ).stdout.strip()
    try:
        if git("rev-parse", "HEAD") != REVISION or git("status", "--porcelain", "--untracked-files=no"):
            raise RuntimeError("deeptutor_revision_mismatch")
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("deeptutor_installation_unavailable") from exc


def _request(port, message, timeout=15):
    with connect(f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24, open_timeout=5) as ws:
        ws.send(json.dumps(dict(protocol_version="2.0", **message)))
        return json.loads(ws.recv(timeout=timeout))


def _http(api, path, **kw):
    return api.get(path, **kw).raise_for_status().json()


def _close(key):
    entry = _LIVE.pop(key, None)
    if entry:
        entry[0].close()


def _clear_operation(server):
    server.lesson_help_context = []
    server.lesson_selected_context = None
    server.lesson_example_id = None
    server.lesson_assessment_guidance = None
    server.lesson_navigation = {}
    server.lesson_navigation_transition = None
    server.lesson_confirm_scope_check = None
    server.lesson_status_scope_check = None
    server.lesson_grade_submission = None
    server.lesson_assess_allowed = False
    server.lesson_diagnostic = False
    server.lesson_opening = False
    server.lesson_diagnostic_goals = {}
    server.lesson_issued_point = None
    server.lesson_card_submission = None
    server.lesson_operation = None
    server.lesson_status = None


def _allow_text_assessment(text_answer, state, content, *, assessment_guidance=None):
    """Only an explicitly identified learner response can be assessed.

    A nonempty control instruction can arrive after a teacher text prompt too.
    It must never be interpreted as evidence of learner performance.
    """
    return bool(text_answer is True and assessment_guidance is None
                and state.get("text_prompt") and not state.get("pending_question")
                and not state.get("active_action") and isinstance(content, str) and content.strip())


@atexit.register
def _shutdown():
    for key in list(_LIVE):
        _close(key)


class MasteryRejected(ValueError):
    """Input rejected before any native mutation was sent."""


class MasteryAdapter:
    """Synchronous server-only API. Bindings must be unique per generation."""

    def __init__(self, root: Path, *, guard):
        self.root = Path(root).resolve()
        self.guard = guard

    @contextmanager
    def _binding(self, binding):
        if not isinstance(binding, str) or not binding or len(binding) > 500:
            raise MasteryRejected("invalid_binding")
        key = str(self.root / _digest(binding))
        with _GUARD:
            lock = _LOCKS.setdefault(key, threading.RLock())
        with lock:
            folder = Path(key)
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            journal = folder / "journal.json"
            def load():
                return json.loads(journal.read_text()) if journal.exists() else {
                    "version": 1, "path_id": "", "session_id": "", "commands": {},
                    "events": [], "active": None, "turn_id": "", "seq": 0,
                }
            def authorize(data):
                if self.guard is None:
                    raise GuardDenied("lesson_guard_required")
                effective = replace(self.guard, retained=tuple(data.get("exposed_sources", ())))
                effective.check(binding, "binding")
                identity = effective.identity()
                if data.get("guard_identity", identity if not data["path_id"] else None) != identity:
                    raise GuardDenied("lesson_generation_changed")
                return effective, identity
            data = load()
            _NAMESPACES[binding] = data.get("id_namespace", binding)
            try:
                effective, identity = authorize(data)
            except GuardDenied:
                _close(key)
                raise
            if key not in _LIVE:
                stack = ExitStack()
                try:
                    file = stack.enter_context((folder / "lock").open("a"))
                    try:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise RuntimeError("mastery_binding_busy") from exc
                    # Another process may have updated the journal between the
                    # first read and acquiring ownership of the native runtime.
                    latest = load()
                    if latest != data:
                        data = latest
                        _NAMESPACES[binding] = data.get("id_namespace", binding)
                        effective, identity = authorize(data)
                    _pin()
                    from .sandbox import verified_source
                    source = verified_source(self.root)
                    native = stack.enter_context(runtime(
                        folder / "tutor", file.fileno(), gateway_factory=mastery_gateway,
                        suppress_setup_intro=True, sandboxed=True, source_root=source,
                        lesson_mcp=effective.lesson_tools is not None,
                    ))
                    _LIVE[key] = (stack, native)
                except BaseException:
                    stack.close()
                    raise
            try:
                data["guard_identity"] = identity
                _, _, server, _ = _LIVE[key][1]
                server.lesson_guard = effective
                server.lesson_binding = binding
                yield key, journal, data, _LIVE[key][1]
            except BaseException:
                _close(key)
                raise
            finally:
                # A paused native turn must keep its owner alive until a reply.
                if not data.get("active") and not data.get("keep_alive"):
                    _close(key)

    def _check(self, binding, stage):
        server = _LIVE[str(self.root / _digest(binding))][1][2]
        server.lesson_guard.check(binding, stage)

    def exposure_keys(self, binding):
        """Read only the source keys needed to reauthorize prior exposure."""
        if self.guard is None:
            raise GuardDenied("lesson_guard_required")
        self.guard.check(binding, "exposure_keys")
        key = str(self.root / _digest(binding))
        with _GUARD:
            lock = _LOCKS.setdefault(key, threading.RLock())
        with lock:
            folder = Path(key)
            if not folder.exists():
                return ()
            with (folder / "lock").open("a") as file:
                if key not in _LIVE:
                    try:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise RuntimeError("mastery_binding_busy") from exc
                journal = folder / "journal.json"
                data = json.loads(journal.read_text()) if journal.exists() else {}
                return tuple(data.get("exposed_sources", ()))

    def _event(self, journal, data, event_id, kind, payload):
        if any(e["event_id"] == event_id for e in data["events"]):
            return
        data["events"].append({
            "event_id": event_id, "cursor": len(data["events"]) + 1,
            "type": kind, "data": payload,
        })
        _save(journal, data)

    def _record(self, binding, journal, data, event):
        if event["type"] in ("content", "wait_for_input", "ask_user", "tool_call", "tool_result", "done"):
            self._check(binding, "stream")
        turn_id = event.get("turn_id") or data["turn_id"]
        if turn_id:
            if data["turn_id"] and data["turn_id"] != turn_id:
                raise RuntimeError("mastery_turn_mismatch")
            data["turn_id"] = turn_id
            current = data.get("current_command")
            if current and data["commands"][current]["kind"] == "start":
                data["commands"][current]["turn_id"] = turn_id
        if event.get("session_id"):
            sid = event["session_id"]
            if data["session_id"] and sid != data["session_id"]:
                raise RuntimeError("mastery_session_mismatch")
            data["session_id"] = sid
        server = _LIVE[str(self.root / _digest(binding))][1][2]
        server.lesson_session_id = data["session_id"]
        server.lesson_turn_id = data["turn_id"]
        operation = data.get("commands", {}).get(data.get("current_command"))
        if operation and turn_id and operation.get("turn_id") == turn_id:
            receipt = _answer_event(binding, operation, event)
            if receipt:
                operation["answer_receipt"] = receipt
            if event["type"] == "tool_result":
                quiz = ((event.get("metadata") or {}).get("tool_metadata") or {}).get("mastery_quiz") or {}
                point, question = quiz.get("knowledge_point_id"), quiz.get("question_id")
                if (quiz.get("status") == "registered" and isinstance(question, str) and question
                    and point in getattr(server, "lesson_points", set())
                    and getattr(server, "lesson_issued_point", None) in (None, point)):
                    data.setdefault("issued_questions", {})[_id(binding, "question", question)] = _id(binding, "point", point)
        if turn_id:
            seen = getattr(server, "lesson_seen_turns", set())
            seen.add(turn_id)
            server.lesson_seen_turns = seen
        # The native confirmation is authoritative. SDK versions may omit the
        # tool name from the streamed result, so persist it on the next event.
        if event["type"] in ("tool_result", "wait_for_input", "ask_user", "done", "content"):
            presentation = getattr(server, "lesson_presentation", None)
            if (presentation and len(presentation) == 4
                and presentation[1:3] == (turn_id, data.get("current_command"))
                and not data.get("presentation_pending")):
                data["presentation_pending"] = {"id": presentation[0], "turn_id": turn_id,
                    "question_id": _id(binding, "question", presentation[3]),
                    "knowledge_point_id": _id(binding, "point", server.lesson_issued_point)
                    if getattr(server, "lesson_issued_point", None) else None}
                _save(journal, data)
        seq = event.get("seq", 0)
        data["seq"] = max(data["seq"], seq)
        kind = event["type"]
        if kind in ("wait_for_input", "ask_user"):
            action = _id(binding, "action", [turn_id, seq])
            data["active"] = {"action_id": action, "prompt": event.get("content", ""),
                              "turn_id": _id(binding, "turn", turn_id)}
            questions = (event.get("metadata", {}).get("ask_user") or {}).get("questions", [])
            data["reply_questions"] = {}
            public = []
            for q in questions:
                public_id = _id(binding, "reply_question", [action, q["id"]])
                data["reply_questions"][public_id] = q["id"]
                public.append({"id": public_id, "prompt": q.get("prompt", ""),
                               "header": q.get("header"), "options": q.get("options", []),
                               "multi_select": q.get("multi_select", False),
                               "allow_free_text": q.get("allow_free_text", True)})
            if public:
                data["active"]["questions"] = public
            command = data.get("current_command")
            self._event(journal, data, action, "ask_user", {
                **data["active"], "command_id": _id(binding, "command", command) if command else None})
        elif (kind == "content" and event.get("content")
              and not (getattr(server, "lesson_diagnostic", False)
                       and (data.get("presentation_pending") or {}).get("turn_id") == turn_id)):
            # After a diagnostic card is issued, its public prompt is the
            # presentation. Native follow-up prose can contain the private key.
            command = data.get("current_command")
            projection = {}
            if getattr(server, "lesson_guard", None) and self.guard.lesson_tools:
                projection["display_receipts"] = [
                    {k: v[k] for k in ("type", "active", "status", "goal", "goalLabel", "shownParts") if k in v}
                    for v in getattr(server, "lesson_refs", {}).values()
                    if v.get("type") == "object" and v.get("status") == "shown" and v.get("active")
                ]
            self._event(journal, data, _id(binding, "stream", [turn_id, seq]),
                        "content", {"text": event["content"], "turn_id": _id(binding, "turn", turn_id),
                                    "command_id": _id(binding, "command", command) if command else None,
                                    **projection})
        elif kind in ("error", "done"):
            terminal_status = _terminal(event, data.get("terminal"))
            from .mastery_gateway import diagnostic
            metadata = event.get("metadata") or {}
            code = metadata.get("error_code")
            diagnostic("native_terminal", event=kind, status=terminal_status,
                       code=code if code in {"capability_incomplete", "start_turn_rejected"} else None,
                       seq=event.get("seq"))
            if terminal_status:
                data["terminal"] = {"turn_id": turn_id, "seq": seq, "status": terminal_status}
        if kind == "done" and (data.get("terminal") or {}).get("status") == "completed":
            data["active"] = None
            data["keep_alive"] = False
        if kind not in ("content", "wait_for_input", "ask_user"):
            _save(journal, data)

    def _stream(self, binding, journal, data, port, request):
        with connect(f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24, open_timeout=5) as ws:
            ws.send(json.dumps(dict(protocol_version="2.0", **request), ensure_ascii=False))
            buffered = None
            named = bool(data.get("session_named"))
            while True:
                event = json.loads(ws.recv(timeout=30 if request["type"] == "subscribe_turn" else 200))
                if not named and event.get("session_id"):
                    named = _name_session(self, binding, event["session_id"])
                    data["session_named"] = named
                if event["type"] == "content":
                    if buffered is None:
                        buffered = dict(event)
                    else:
                        buffered["content"] += event.get("content", "")
                        buffered["seq"] = event["seq"]
                    continue
                if buffered is not None:
                    self._record(binding, journal, data, buffered)
                    buffered = None
                if event["type"] == "protocol_error":
                    if event.get("error_code") == "start_turn_rejected" and not event.get("turn_id"):
                        return "rejected"
                    return "unknown"
                self._record(binding, journal, data, event)
                if event["type"] in ("wait_for_input", "ask_user"):
                    return "waiting_input"
                if event["type"] == "done":
                    return "ready" if (data.get("terminal") or {}).get("status") == "completed" else "unknown"
                if event["type"] == "error":
                    if (data.get("terminal") or {}).get("status") == "failing":
                        continue
                    return "unknown"

    def _snapshot(self, binding, data, api, *, guard=None):
        if guard is None:
            self._check(binding, "path_read")
        else:
            guard.check(binding, "path_read")
        if not data["path_id"]:
            return {"path_revision": 0, "map": [], "pending_question": None,
                    "active_action": None, "attempts": [], "active_module_id": None,
                    "active_point_id": None, "native_schedule": None}, {}
        topic = _http(api, "topics/" + data["path_id"])
        progress = _http(api, "progress/" + data["path_id"])
        if topic["path_id"] != data["path_id"] or progress["book_id"] != data["path_id"]:
            raise RuntimeError("mastery_path_mismatch")
        def public_question(q):
            if not q:
                return None
            result = {"question_id": _id(binding, "question", q["question_id"]),
                      "prompt": q.get("prompt", ""), "question_type": q.get("question_type", ""),
                      "options": q.get("options", [])}
            if q.get("questions"):
                result["questions"] = [public_question(x) for x in q["questions"]]
            return result
        pending = public_question(topic.get("next", {}).get("pending_question"))
        if pending:
            issued_point = data.get("issued_questions", {}).get(pending["question_id"])
            if issued_point:
                pending["knowledge_point_id"] = issued_point
        link = data.get("presentation_link") or {}
        if pending and link.get("question_id") == pending["question_id"]:
            pending["presentation_id"] = link["id"]
            if link.get("knowledge_point_id"):
                pending["knowledge_point_id"] = link["knowledge_point_id"]
        modules = []
        visuals = {p["id"]: p.get("required_visual_tasks", [])
                   for m in progress.get("modules", []) for p in m.get("knowledge_points", [])}
        native_refs = data.get("native_refs", {})
        refs = {}
        for point_id, entry in native_refs.items():
            refs[point_id] = entry["client_ref"]
            if entry["client_ref"] is not None:
                refs[entry["module_id"]] = entry["client_ref"]
        actual_ids = {m["id"] for m in topic.get("map", {}).get("modules", [])}
        actual_ids.update(p["id"] for m in topic.get("map", {}).get("modules", [])
                          for p in m.get("knowledge_points", []))
        if not refs.keys() <= actual_ids:
            raise RuntimeError("mastery_client_ref_mismatch")
        native_points = {p["id"]: m["id"] for m in topic.get("map", {}).get("modules", [])
                         for p in m.get("knowledge_points", [])}
        if native_refs and (native_points.keys() != native_refs.keys() or any(
            native_points[p] != entry["module_id"] for p, entry in native_refs.items()
        )):
            raise RuntimeError("mastery_client_ref_mismatch")
        source_keys = data.get("source_keys", {})
        source_ids = {s["id"] for s in topic.get("sources", [])}
        if not source_keys.keys() <= source_ids:
            raise RuntimeError("mastery_source_ref_mismatch")
        if data.get("outline_expected") and any(
            not set(p.get("topic_source_ids", [])) <= source_keys.keys()
            for m in topic.get("map", {}).get("modules", []) for p in m.get("knowledge_points", [])
        ):
            raise RuntimeError("mastery_source_ref_mismatch")
        for m in topic.get("map", {}).get("modules", []):
            points = [{"id": _id(binding, "point", p["id"]), "name": p["name"],
                       "client_ref": refs.get(p["id"]),
                       "status": p.get("status"), "mastery": p.get("mastery"),
                       "prerequisite_ids": [_id(binding, "point", x) for x in p.get("prerequisite_ids", [])],
                       "source_refs": [source_keys[x] for x in p.get("topic_source_ids", [])
                                       if x in source_keys],
                       "required_visual_tasks": visuals.get(p["id"], [])}
                      for p in m.get("knowledge_points", [])]
            modules.append({"id": _id(binding, "module", m["id"]), "name": m["name"],
                            "client_ref": refs.get(m["id"]),
                            "objective": m.get("objective", ""), "knowledge_points": points})
        expected = data.get("outline_expected")
        if expected:
            by_ref = {p["client_ref"]: p for m in modules for p in m["knowledge_points"]}
            for ref, spec in expected.items():
                point = by_ref.get(ref)
                if (not point or point["name"] != spec["title"]
                    or set(point["prerequisite_ids"]) != {by_ref[d]["id"] for d in spec["prerequisite_ids"] if d in by_ref}
                    or any(d not in by_ref for d in spec["prerequisite_ids"])
                    or set(point["source_refs"]) != set(spec["source_refs"])
                    or set(point["required_visual_tasks"]) != set(spec["required_visual_tasks"])):
                    raise RuntimeError("mastery_outline_semantics_mismatch")
        attempts = [{"question_id": _id(binding, "question", a["question_id"]),
                     "knowledge_point_id": _id(binding, "point", a["knowledge_point_id"]),
                     "result": a.get("result"), "independent": a.get("independent"),
                     "correct": a.get("is_correct") if type(a.get("is_correct")) is bool else None,
                     "assistance_used": a.get("assistance_used"), "voided": a.get("voided")}
                    for a in progress.get("quiz_attempts", [])]
        for signed in data.get("portable_submissions", []):
            receipt = signed["receipt"]
            attempts.append({"question_id": receipt["question_id"],
                "knowledge_point_id": receipt["point_id"], "result": None,
                "independent": None, "correct": None, "assistance_used": None, "voided": False})
        text_prompt = None
        terminal = data.get("terminal")
        if terminal and terminal.get("status") == "completed" and not pending and not data.get("active"):
            turn = _id(binding, "turn", terminal["turn_id"])
            text = "".join(e["data"].get("text", "") for e in _visible_events(binding, data)
                           if e["type"] == "content" and e["data"].get("turn_id") == turn)
            # A completed text turn can invite a response without opening a native interaction.
            questions = list(re.finditer(
                r"[^.!?\n]{1,500}\?|(?:скажите|напишите|укажите|назовите)\s*,?\s+"
                r"(?:како[ейуюи]|каки[ехм]|сколько|как|чему)[^.!?\n]{1,400}[.!?]|"
                r"(?:tell me|please (?:say|tell me|write))\s+(?:what|which|how|when|why)"
                r"[^.!?\n]{1,400}[.!?]",
                text, re.IGNORECASE))
            if questions and len(text) - questions[-1].end() <= 160:
                text_prompt = {"action_id": _id(binding, "text_prompt", turn),
                               "prompt": questions[-1].group().strip(), "turn_text": text[-8000:]}
        if not text_prompt and not pending and not data.get("active"):
            text_prompt = data.get("imported_text_prompt")
        state = {"path_revision": topic["path_revision"], "map": modules,
                 "pending_question": pending, "active_action": data.get("active"),
                 "text_prompt": text_prompt,
                 "attempts": attempts,
                 "native_schedule": _native_schedule(binding, topic, native_points,
                     {m["id"] for m in topic.get("map", {}).get("modules", [])}),
                 "active_module_id": _id(binding, "module", topic["next"]["module_id"])
                 if topic.get("next", {}).get("module_id") else None,
                 "active_point_id": _id(binding, "point", topic["next"]["knowledge_point_id"])
                 if topic.get("next", {}).get("knowledge_point_id") else None}
        return state, topic

    def _progress_events(self, binding, journal, data, api):
        if not data["path_id"]:
            return
        # Fetch with an overlap. The provider cursor is a revision, not an event ID.
        cursor = data.get("path_cursor", 0)
        events = _http(api, "progress/" + data["path_id"] + "/events",
                       params={"after_revision": max(0, cursor - 1)})["events"]
        for e in events:
            self._event(journal, data, _id(binding, "path_event", e["id"]), "path_event",
                        {"event_type": e["event_type"], "path_revision": e["revision"]})
            cursor = max(cursor, e["revision"])
        data["path_cursor"] = cursor
        _save(journal, data)

    def _result(self, binding, journal, data, api, status, *, command_id=None):
        self._check(binding, "delivery")
        state, _ = self._snapshot(binding, data, api)
        command_id = command_id or data.get("current_command")
        operation = data.get("commands", {}).get(command_id, {})
        transition = None
        if operation.get("answer_question") and status in {"ready", "waiting_input"}:
            end = state.get("path_revision")
            if type(end) is int and end >= 2:
                events = _http(api, "progress/" + data["path_id"] + "/events",
                               params={"after_revision": end - 2})["events"]
                transition = _answer_transition(binding, command_id, operation, data, state, events)
            if transition:
                state["answer_transition"] = transition
        checked_status = _answer_status(status, state, operation)
        if checked_status != status:
            status = checked_status
            operation["status"] = status
            data["keep_alive"] = False
            _save(journal, data)
        self._progress_events(binding, journal, data, api)
        question = state["pending_question"]
        pending = data.get("presentation_pending") or {}
        if (question and pending.get("turn_id") == data.get("turn_id")
            and pending.get("question_id") == question["question_id"] and status in ("ready", "waiting_input")):
            data["presentation_link"] = {"id": pending["id"], "question_id": question["question_id"],
                                         "knowledge_point_id": pending.get("knowledge_point_id")}
            data.pop("presentation_pending", None)
            question["presentation_id"] = pending["id"]
            if pending.get("knowledge_point_id"):
                question["knowledge_point_id"] = pending["knowledge_point_id"]
            _save(journal, data)
        if question and status in ("ready", "waiting_input"):
            self._event(journal, data, _id(binding, "card", question["question_id"]), "question", question)
        # Failed or uncertain dialogue may contain plausible text before the
        # native terminal error. Keep it private and never replay it as a lesson.
        visible_data = data
        if status == "requires_review" and operation.get("answer_question"):
            public_command = _id(binding, "command", command_id)
            visible_data = {**data, "events": [e for e in data["events"]
                if e["data"].get("command_id") != public_command]}
        events = _visible_events(binding, visible_data)
        result = {"status": status, "state": state, "events": events,
                  "action_id": (state["active_action"] or {}).get("action_id")}
        if status == "requires_review" and operation.get("answer_receipt"):
            result["answer_receipt"] = {"question_id": operation["answer_question"],
                                        "status": operation["answer_receipt"]}
        if status == "failed":
            result["unchanged"] = True
        return result

    def _failed_status(self, binding, data, api, op):
        state, _ = self._snapshot(binding, data, api)
        return "failed" if op.get("before") == _state_digest(state) else "requires_review"

    def create(self, binding_id: str, topic: dict):
        if self.guard is None or self.guard.purpose not in {"study", "authoring"}:
            raise GuardDenied("topic_creation_not_authorized")
        if isinstance(topic, dict) and isinstance(topic.get("objectives"), list) and any(
            isinstance(o, dict) and (o.get("id") or o.get("required_visual_tasks") or o.get("source_refs"))
            for o in topic["objectives"]
        ):
            from .mastery_authoring import prepare
            return prepare(self, binding_id, topic, materialize=True)
        if not isinstance(topic, dict) or not topic.get("title") or not topic.get("objectives"):
            raise MasteryRejected("invalid_topic")
        language = topic.get("teaching_language", "ru")
        if not valid_teaching_language(language):
            raise MasteryRejected("invalid_teaching_language")
        objectives = topic["objectives"]
        if not isinstance(objectives, list) or len(objectives) > 100 or any(
            not isinstance(o, dict) or not o.get("title") for o in objectives
        ):
            raise MasteryRejected("invalid_objectives")
        refs = [o.get("id") for o in objectives]
        if (any(ref is not None and (not isinstance(ref, str) or not ref) for ref in refs)
            or len({ref for ref in refs if ref}) != len([ref for ref in refs if ref])
            or any(o.get("required_visual_tasks") for o in objectives)):
            raise MasteryRejected("invalid_objective_references")
        if any(not set(o.get("prerequisite_ids", [])) <= set(refs) for o in objectives):
            raise MasteryRejected("invalid_prerequisites")
        native_topic = {"name": topic["title"], "goal": topic.get("description") or topic["title"],
                        "modules": [{"name": o["title"], "objective": o.get("description") or o["title"],
                                     "knowledge_points": [{"name": o["title"], "type": "procedure",
                                         "client_ref": o.get("id") or "",
                                         "prerequisite_refs": o.get("prerequisite_ids", [])}]}
                                    for o in objectives]}
        with self._binding(binding_id) as (_, journal, data, (api, _port, *_)):
            fingerprint = _digest(topic)
            if data.get("topic_digest") not in (None, fingerprint):
                raise MasteryRejected("binding_topic_conflict")
            data["topic_digest"] = fingerprint
            data["teaching_language"] = language
            data["learner_context"] = _learner_context(topic)
            data["client_refs"] = refs
            if not data["path_id"]:
                self._check(binding_id, "create")
                if data.get("creating"):
                    topics = _http(api, "topics")["topics"]
                    if not isinstance(topics, list) or len(topics) != 1:
                        return self._result(binding_id, journal, data, api, "unknown")
                    data["path_id"] = topics[0]["path_id"]
                else:
                    if _http(api, "topics")["topics"]:
                        raise RuntimeError("mastery_home_not_empty")
                    data["creating"] = True
                    _save(journal, data)
                    response = api.post("topics", json=native_topic)
                    response.raise_for_status()
                    data["path_id"] = response.json()["path_id"]
                data["creating"] = False
                _save(journal, data)
            return self._result(binding_id, journal, data, api, "ready")

    def read(self, binding_id: str):
        return self.recover(binding_id)

    def read_schedule(self, binding_id: str):
        """Read the current native topic without reconciling or writing a command."""
        if not isinstance(binding_id, str) or not binding_id or len(binding_id) > 500 or self.guard is None:
            raise GuardDenied("lesson_guard_required")
        self.guard.check(binding_id, "binding")
        key = str(self.root / _digest(binding_id))
        with _GUARD:
            lock = _LOCKS.setdefault(key, threading.RLock())
        if not lock.acquire(blocking=False):
            raise RuntimeError("mastery_binding_busy")
        try:
            folder = Path(key)
            if not folder.exists():
                return None
            with ExitStack() as stack:
                if key not in _LIVE:
                    file = stack.enter_context((folder / "lock").open("a"))
                    try:
                        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError as exc:
                        raise RuntimeError("mastery_binding_busy") from exc
                journal = folder / "journal.json"
                data = json.loads(journal.read_text()) if journal.exists() else {"path_id": ""}
                _NAMESPACES[binding_id] = data.get("id_namespace", binding_id)
                effective = replace(self.guard, retained=tuple(data.get("exposed_sources", ())))
                effective.check(binding_id, "binding")
                if data.get("guard_identity", effective.identity() if not data["path_id"] else None) != effective.identity():
                    raise GuardDenied("lesson_generation_changed")
                if not data["path_id"]:
                    return None
                if key in _LIVE:
                    api = _LIVE[key][1][0]
                else:
                    if data.get("active") or data.get("keep_alive") or any(
                        c.get("status") in {"sent", "unknown", "requires_review"}
                        for c in data.get("commands", {}).values()
                    ):
                        raise RuntimeError("mastery_binding_busy")
                    _pin()
                    from .sandbox import verified_source
                    api = stack.enter_context(runtime(folder / "tutor", file.fileno(), gateway_factory=mastery_gateway,
                        suppress_setup_intro=True, sandboxed=True, source_root=verified_source(self.root),
                        lesson_mcp=effective.lesson_tools is not None))[0]
                effective.check(binding_id, "delivery")
                state, _ = self._snapshot(binding_id, data, api, guard=effective)
                effective.check(binding_id, "delivery")
                return state["native_schedule"]
        finally:
            lock.release()

    def export_state(self, binding_id):
        from .mastery_transfer import export_state

        return export_state(self, binding_id)

    def import_state(self, binding_id, topic, provider_state, *, command_id):
        from .mastery_transfer import import_state

        return import_state(self, binding_id, topic, provider_state, command_id=command_id)

    def intent(self, binding_id: str, *, command_id, session_ref, content, language="ru"):
        from .mastery_intent import intent
        return intent(self, binding_id, command_id=command_id, session_ref=session_ref,
                      content=content, language=language)

    def recover_intent(self, binding_id: str, *, command_id, session_ref):
        from .mastery_intent import recover_intent
        return recover_intent(self, binding_id, command_id=command_id, session_ref=session_ref)

    def help(self, binding_id, **kwargs):
        from .mastery_help import help_turn
        return help_turn(self, binding_id, **kwargs)

    def recover_help(self, binding_id, *, command_id):
        from .mastery_help import recover_help
        return recover_help(self, binding_id, command_id=command_id)

    def revise(self, binding_id: str, **kwargs):
        from .mastery_revision import revise
        return revise(self, binding_id, **kwargs)

    def recover_revision(self, binding_id: str, *, command_id, session_ref):
        from .mastery_revision import recover_revision
        return recover_revision(self, binding_id, command_id, session_ref=session_ref)

    def prepare(self, binding_id: str, topic: dict):
        if self.guard is None or self.guard.purpose != "authoring":
            raise GuardDenied("authoring_not_authorized")
        from .mastery_authoring import prepare
        return prepare(self, binding_id, topic)

    def draft(self, binding_id: str, *, command_id: str, name: str, goal: str, must_cover=(),
              teaching_language="ru"):
        """Generate one private native outline draft. An uncertain send is never retried."""
        from .mastery_authoring import draft
        return draft(self, binding_id, command_id=command_id, name=name, goal=goal,
                     must_cover=must_cover, teaching_language=teaching_language)

    def read_draft(self, binding_id: str, command_id: str):
        """Read a saved draft receipt without calling the model."""
        with self._binding(binding_id) as (_, _, data, _):
            self._check(binding_id, "draft_delivery")
            record = data.get("drafts", {}).get(command_id)
            return {"status": record.get("status", "unknown") if record else "absent", "draft": record.get("draft") if record else None,
                    "audit": record.get("audit") if record else None}

    def turn(self, binding_id: str, *, command_id: str, content: str,
             mastery_answer=None, user_reply=None, help_context=None, learner_context=None, lesson_context=None,
             example_task=False, assessment_guidance=None, text_answer=False, diagnostic=False,
             diagnostic_goals=None, opening=False, teacher_style=None):
        if self.guard is None or self.guard.purpose != "study":
            raise GuardDenied("study_not_authorized")
        if not command_id or len(command_id) > 200 or not isinstance(content, str):
            raise MasteryRejected("invalid_command")
        if teacher_style is not None:
            allowed_style = {"start": {"watch", "question", "example", "independent"},
                "questions": {"none", "one", "open"}, "length": {"compact", "balanced", "detailed"},
                "initiative": {"wait", "suggest"}, "directness": {"gentle", "direct"},
                "warmth": {"warm", "reserved", "neutral"},
                "format": {"text", "audio", "video", "animation", "image"}}
            if not isinstance(teacher_style, dict) or any(
                not isinstance(v, str) or v not in allowed_style.get(k, ()) for k, v in teacher_style.items()
            ):
                raise MasteryRejected("invalid_teacher_style")
        if mastery_answer is not None and user_reply is not None:
            raise MasteryRejected("ambiguous_answer")
        if type(opening) is not bool or (opening and (
            mastery_answer is not None or user_reply is not None or help_context is not None
            or lesson_context is not None or example_task or assessment_guidance is not None
            or text_answer or diagnostic or diagnostic_goals is not None
        )):
            raise MasteryRejected("invalid_opening")
        if type(text_answer) is not bool or (text_answer and (
            mastery_answer is not None or user_reply is not None or example_task or help_context is not None
        )):
            raise MasteryRejected("invalid_text_answer")
        if type(diagnostic) is not bool or (diagnostic and (
            mastery_answer is not None or user_reply is not None or example_task or text_answer
            or help_context is not None or len(content) > 16000
        )):
            raise MasteryRejected("invalid_diagnostic")
        if diagnostic_goals is not None:
            try:
                if (not diagnostic or not isinstance(diagnostic_goals, list)
                    or not 0 < len(diagnostic_goals) <= 100):
                    raise ValueError
                ids = set()
                for entry in diagnostic_goals:
                    if (not isinstance(entry, dict) or set(entry) != {"goalId", "title"}
                        or not isinstance(entry["goalId"], str)
                        or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", entry["goalId"])
                        or entry["goalId"] in ids or not isinstance(entry["title"], str)
                        or not 0 < len(entry["title"]) <= 500
                        or any(ord(c) < 32 for c in entry["title"])):
                        raise ValueError
                    ids.add(entry["goalId"])
            except (ValueError, TypeError) as exc:
                raise MasteryRejected("invalid_diagnostic_goals") from exc
        if lesson_context is not None and (not isinstance(lesson_context, dict) or
                len(json.dumps(lesson_context, ensure_ascii=False).encode()) > 8192):
            raise MasteryRejected("invalid_lesson_context")
        if type(example_task) is not bool or (example_task and (
            not self.guard.lesson_tools or not lesson_context
            or not isinstance(lesson_context.get("presentationId"), str)
            or not lesson_context["presentationId"] or mastery_answer is not None or user_reply is not None
        )):
            raise MasteryRejected("invalid_example_task")
        if assessment_guidance is not None:
            assessment_guidance = _assessment_guidance(assessment_guidance)
            if mastery_answer is not None or user_reply is not None:
                raise MasteryRejected("assessment_guidance_pending")
        fingerprint = _digest([content, mastery_answer, user_reply] if help_context is None else
                              [content, mastery_answer, user_reply, help_context])
        if lesson_context is not None:
            fingerprint = _digest([fingerprint, lesson_context])
        if example_task:
            fingerprint = _digest([fingerprint, "example_task"])
        if text_answer:
            fingerprint = _digest([fingerprint, "text_answer"])
        if diagnostic:
            fingerprint = _digest([fingerprint, "diagnostic"])
        if opening:
            fingerprint = _digest([fingerprint, "opening"])
        if diagnostic_goals is not None:
            fingerprint = _digest([fingerprint, "diagnostic_goals", diagnostic_goals])
        if assessment_guidance is not None:
            fingerprint = _digest([fingerprint, "assessment_guidance", assessment_guidance])
        if teacher_style is not None:
            fingerprint = _digest([fingerprint, "teacher_style", teacher_style])
        with self._binding(binding_id) as (_, journal, data, (api, port, *_)):
            if learner_context is not None:
                self._check(binding_id, "learner_context")
                context = _learner_context({"learner_context": learner_context})
                if data.get("learner_context") and data["learner_context"] != context:
                    raise MasteryRejected("learner_context_conflict")
                if context and not data.get("learner_context"):
                    data["learner_context"] = context
                    _save(journal, data)
            old = data["commands"].get(command_id)
            if old:
                if old["digest"] != fingerprint:
                    raise MasteryRejected("command_conflict")
                return self._recover(binding_id, journal, data, api, port, command_id)
            if opening and any(c.get("kind") in {"start", "reply"} for c in data["commands"].values()):
                raise MasteryRejected("opening_already_started")
            if not data["path_id"]:
                raise MasteryRejected("binding_not_created")
            if any(c["status"] in ("sent", "unknown", "requires_review") for c in data["commands"].values()):
                return self._result(binding_id, journal, data, api, "unknown")
            if _legacy_uncertain(data):
                return self._result(binding_id, journal, data, api, "requires_review")
            state, topic = self._snapshot(binding_id, data, api)
            from .navigation import eligible_points

            navigation = eligible_points(assessment_guidance, topic, data.get("native_refs", {}))
            scoped_diagnostic_goals = {}
            if diagnostic_goals is not None:
                requested = {g["goalId"] for g in diagnostic_goals}
                by_goal = {}
                for point, ref in data.get("native_refs", {}).items():
                    goal = ref.get("client_ref")
                    if goal not in requested:
                        continue
                    if goal in by_goal:
                        raise MasteryRejected("diagnostic_goal_mismatch")
                    by_goal[goal] = point
                if any(g["goalId"] not in by_goal for g in diagnostic_goals):
                    raise MasteryRejected("diagnostic_goal_mismatch")
                scoped_diagnostic_goals = {g["goalId"]: {
                    "point": by_goal[g["goalId"]], "title": g["title"]} for g in diagnostic_goals}
            if assessment_guidance is not None:
                self._check(binding_id, "assessment_guidance")
                if state.get("pending_question") or state.get("active_action"):
                    raise MasteryRejected("assessment_guidance_pending")
            if example_task and (state.get("pending_question") or state.get("active_action")):
                raise MasteryRejected("example_task_pending")
            if diagnostic and (state.get("pending_question") or state.get("active_action")):
                raise MasteryRejected("diagnostic_pending")
            from .mastery_help import context_for
            help_texts = context_for(data, help_context or [],
                (state["active_action"] or state.get("text_prompt") or {}).get("action_id"),
                (state["pending_question"] or {}).get("question_id"))
            request = None
            if user_reply is not None:
                active = state["active_action"]
                if not active or user_reply.get("action_id") != active["action_id"]:
                    raise MasteryRejected("stale_action")
                native_active = _request(port, {"type": "check_active_turn", "session_id": data["session_id"]})
                if native_active.get("turn_id") != data["turn_id"] or native_active.get("status") != "waiting_input":
                    raise MasteryRejected("stale_action")
                request = {"type": "submit_user_reply", "turn_id": data["turn_id"],
                           "command_id": _id(binding_id, "command", command_id),
                           "text": user_reply.get("text", content)}
                if user_reply.get("answers"):
                    ids = data.get("reply_questions", {})
                    answers = user_reply["answers"]
                    if not isinstance(answers, dict) or not answers.keys() <= ids.keys():
                        raise MasteryRejected("stale_reply_part")
                    request["answers"] = [{"questionId": ids[k], "text": v} for k, v in answers.items()]
            else:
                if state["active_action"]:
                    raise MasteryRejected("reply_required")
                language = data.get("teaching_language", "ru")
                request = {"type": "start_turn", "capability": "mastery_path",
                           "workspace_mode": "mastery_path", "mastery_path_id": data["path_id"],
                           "mastery_session_mode": "study", "language": language,
                           "reply_language_override": language,
                           "client_submission_id": _id(binding_id, "command", command_id),
                           "memory_references": [], "tools": [], "content": content}
                if data["session_id"]:
                    request["session_id"] = data["session_id"]
                if mastery_answer is not None:
                    pending = state["pending_question"]
                    if not pending or mastery_answer.get("question_id") != pending["question_id"]:
                        raise MasteryRejected("stale_question")
                    native_q = topic["next"]["pending_question"]
                    answer = {"question_id": native_q["question_id"], "text": mastery_answer.get("text", content)}
                    if mastery_answer.get("answers"):
                        ids = {p["question_id"]: n["question_id"] for p, n in zip(
                            pending.get("questions", []), native_q.get("questions", []), strict=True)}
                        if not set(mastery_answer["answers"]) <= ids.keys():
                            raise MasteryRejected("stale_question_part")
                        answer["answers"] = {ids[k]: v for k, v in mastery_answer["answers"].items()}
                    request["mastery_answer"] = answer
            data["commands"][command_id] = {"digest": fingerprint, "status": "sent",
                                            "start_seq": data["seq"],
                                            "before": _state_digest(state),
                                            "kind": "reply" if user_reply is not None else "start",
                                            "submission_id": _id(binding_id, "command", command_id),
                                            "turn_id": data["turn_id"] if user_reply is not None else ""}
            if mastery_answer is not None:
                data["commands"][command_id]["answer_question"] = mastery_answer["question_id"]
                if mastery_answer.get("answers"):
                    data["commands"][command_id]["answer_questions"] = list(mastery_answer["answers"])
            data["current_command"] = command_id
            data.pop("imported_text_prompt", None)
            if user_reply is None:
                data["seq"] = 0
                data["turn_id"] = ""
                data["terminal"] = None
            data["keep_alive"] = True
            _save(journal, data)
            self._check(binding_id, "turn")
            data["exposed_sources"] = sorted(set(data.get("exposed_sources", ())) | set(self.guard.selected))
            _save(journal, data)
            _, _, server, _ = _LIVE[str(self.root / _digest(binding_id))][1]
            server.lesson_operation = command_id
            server.lesson_mode = "study"
            server.lesson_teaching_language = data.get("teaching_language", "ru")
            server.lesson_learner_context = data.get("learner_context", {})
            server.lesson_teacher_style = teacher_style or {}
            server.lesson_assessment_guidance = assessment_guidance
            server.lesson_help_context = help_texts
            server.lesson_selected_context = lesson_context
            server.lesson_example_id = lesson_context["presentationId"] if example_task else None
            server.lesson_diagnostic = diagnostic
            server.lesson_opening = opening
            server.lesson_diagnostic_goals = scoped_diagnostic_goals
            server.lesson_diagnostic_selected_goal = None
            server.lesson_diagnostic_request = content if diagnostic else ""
            server.lesson_issued_point = None
            server.lesson_grade_submission = None
            server.lesson_path_id = data["path_id"]
            server.lesson_session_id = data["session_id"]
            server.lesson_turn_id = data["turn_id"] if user_reply is not None else ""
            server.lesson_has_pending = bool(state.get("pending_question"))
            server.lesson_presentation = None
            server.lesson_queued = {}
            server.lesson_active = set()
            server.lesson_available = {}
            server.lesson_known = {}
            server.lesson_refs = {}
            server.lesson_actions = {}
            server.lesson_alias_seq = {}
            server.lesson_action_seq = 0
            server.lesson_point_refs = {point: entry["client_ref"]
                                       for point, entry in data.get("native_refs", {}).items()}
            server.lesson_card_submission = dict(request["mastery_answer"]) if mastery_answer is not None else None
            if server.lesson_card_submission:
                server.lesson_card_submission.pop("text", None)
                if "answers" not in server.lesson_card_submission:
                    server.lesson_card_submission["answer"] = request["mastery_answer"]["text"]
            next_info = topic.get("next", {})
            server.lesson_points = {next_info["knowledge_point_id"]} if next_info.get("knowledge_point_id") else set()
            starting_point = next_info.get("knowledge_point_id")
            server.lesson_native_point = starting_point
            server.lesson_navigation = navigation
            server.lesson_navigation_transition = None
            server.lesson_points.update(navigation)
            server.lesson_points.update(g["point"] for g in server.lesson_diagnostic_goals.values())
            # Qualitative assessment is available only for an actual response
            # to the preceding completed teacher question. Cards use the
            # separate, exact native submission path.
            server.lesson_assess_allowed = _allow_text_assessment(
                text_answer, state, content, assessment_guidance=assessment_guidance)
            server.lesson_assess_point = starting_point
            def current_point():
                current = _http(api, "topics/" + data["path_id"])
                if current["path_id"] != data["path_id"]:
                    raise GuardDenied("lesson_path_changed")
                return current.get("next", {}).get("knowledge_point_id")
            server.lesson_scope_check = lambda: current_point() == starting_point
            def grade_status_scope():
                submission = getattr(server, "lesson_grade_submission", None) or {}
                question = submission.get("question_id")
                if not question:
                    return False
                progress = _http(api, "progress/" + data["path_id"])
                return bool(progress.get("book_id") == data["path_id"] and any(
                    a.get("question_id") == question and a.get("knowledge_point_id") == starting_point
                    for a in progress.get("quiz_attempts", [])))

            server.lesson_status_scope_check = grade_status_scope
            def confirm_scope(question_id):
                current = _http(api, "topics/" + data["path_id"])
                issued = getattr(server, "lesson_issued_point", None)
                return _confirmed_question_scope(current, data["path_id"], question_id, issued,
                                                 getattr(server, "lesson_points", set()))

            server.lesson_confirm_scope_check = confirm_scope
            def current_status():
                self._check(binding_id, "status_read")
                current = _http(api, "topics/" + data["path_id"])
                if (current["path_id"] != data["path_id"]
                    or current.get("next", {}).get("knowledge_point_id") != starting_point
                    and not grade_status_scope()):
                    raise GuardDenied("lesson_path_changed")
                return {"status": "active", "path_id": current["path_id"],
                        "path_revision": current["path_revision"], "path_name": current.get("name", ""),
                        "mode": "study", "next": current.get("next", {})}
            server.lesson_status = current_status
            # A later question may refer to a view confirmed by the client in
            # the preceding turn. Read its scoped reference before inference
            # so the model can select it without guessing a tool result.
            server.lesson_discovery = None
            if self.guard.lesson_tools and mastery_answer is None:
                from .tool_gate import lesson_call

                try:
                    preflight_goal = "Current lesson"
                    if server.lesson_diagnostic_goals:
                        preflight_goal = next((goal for goal, entry in server.lesson_diagnostic_goals.items()
                                               if entry["point"] == starting_point), None)
                    if preflight_goal is not None:
                        server.lesson_discovery = lesson_call(server, "options", {"goal": preflight_goal})
                    if example_task and server.lesson_example_id not in server.lesson_active:
                        raise GuardDenied("example_not_shown")
                except Exception as exc:  # Preflight precedes native dispatch.
                    data["commands"][command_id]["status"] = "rejected"
                    data["keep_alive"] = False
                    _clear_operation(server)
                    _save(journal, data)
                    raise MasteryRejected("lesson_preflight_failed") from exc
            pending = next_info.get("pending_question") or {}
            server.lesson_points.update(q["knowledge_point_id"] for q in pending.get("questions", [])
                                        if q.get("knowledge_point_id"))
            try:
                if user_reply is not None:
                    ack = _request(port, request)
                    if ack["type"] != "command_ack" or not ack.get("accepted"):
                        status = "rejected" if ack["type"] == "command_ack" else "unknown"
                    else:
                        data["active"] = None
                        status = self._stream(binding_id, journal, data, port, {
                            "type": "subscribe_turn", "turn_id": data["turn_id"], "after_seq": data["seq"]})
                else:
                    status = self._stream(binding_id, journal, data, port, request)
            except (OSError, TimeoutError, WebSocketException, httpx.HTTPError):
                status = "unknown"
            if status != "unknown":
                _clear_operation(server)
            terminal = data.get("terminal") or {}
            if (status == "unknown" and terminal.get("status") == "failed"
                    and terminal.get("turn_id") == data["commands"][command_id].get("turn_id")):
                status = self._failed_status(binding_id, data, api, data["commands"][command_id])
            data["keep_alive"] = status == "unknown"
            data["commands"][command_id].update(status=status, turn_id=data["turn_id"])
            _save(journal, data)
            return self._result(binding_id, journal, data, api, status)

    def _locate_submission(self, api, data, op):
        """Find a causal user row, never infer a new turn from an old card."""
        sessions = _http(api, "topics/" + data["path_id"] + "/sessions")["sessions"]
        matches = []
        for session in sessions:
            sid = session["session_id"]
            if data["session_id"] and sid != data["session_id"]:
                continue
            response = api.get(api.base_url.copy_with(path="/api/sessions/" + sid))
            response.raise_for_status()
            for message in response.json().get("messages", []):
                metadata = message.get("metadata") or {}
                if (message.get("role") == "user" and metadata.get("client_submission_id") == op["submission_id"]
                    and metadata.get("turn_id")):
                    matches.append((sid, metadata["turn_id"]))
        return matches[0] if len(matches) == 1 else None

    def _legacy_answer_receipt(self, binding, journal, data, api, port, command_id, op):
        """Read an existing native turn receipt without submitting or generating."""
        terminal = data.get("terminal") or {}
        if (not command_id or data.get("current_command") != command_id or not op
            or op.get("status") != "ready" or op.get("answer_question") or op.get("answer_replay_checked")
            or not op.get("turn_id") or terminal.get("turn_id") != op["turn_id"]
            or terminal.get("status") != "completed"):
            return
        state, _ = self._snapshot(binding, data, api)
        pending = state.get("pending_question") or {}
        if not pending.get("question_id"):
            return
        candidate = {"answer_question": pending["question_id"]}
        receipt = None
        try:
            with connect(f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24, open_timeout=5) as ws:
                ws.send(json.dumps({"protocol_version": "2.0", "type": "subscribe_turn",
                                    "turn_id": op["turn_id"], "after_seq": 0}))
                for _ in range(10000):
                    event = json.loads(ws.recv(timeout=30))
                    if event.get("turn_id") != op["turn_id"]:
                        return
                    found = _answer_event(binding, candidate, event)
                    if found:
                        receipt = found
                    if event.get("type") == "done":
                        break
                    if event.get("type") in {"error", "protocol_error", "ask_user", "wait_for_input"}:
                        return
                else:
                    return
        except (OSError, TimeoutError, ValueError, WebSocketException):
            return
        op["answer_replay_checked"] = True
        if receipt:
            op.update(answer_question=pending["question_id"], answer_receipt=receipt, status="requires_review")
        _save(journal, data)

    def _recover(self, binding, journal, data, api, port, command_id):
        if command_id is None and _legacy_uncertain(data):
            return self._result(binding, journal, data, api, "requires_review")
        if command_id is None:
            candidates = [k for k, v in data["commands"].items() if v["status"] in ("sent", "unknown")]
            command_id = candidates[-1] if candidates else None
        op = data["commands"].get(command_id) if command_id else None
        if command_id is not None and op is None:
            return self._result(binding, journal, data, api, "unknown")
        if command_id is not None and op:
            self._legacy_answer_receipt(binding, journal, data, api, port, command_id, op)
        status = op["status"] if op else ("waiting_input" if data.get("active") else "ready")
        if status in ("sent", "unknown"):
            status = "unknown"
            if op.get("kind") == "start" and not op.get("turn_id") and data["path_id"]:
                match = self._locate_submission(api, data, op)
                if match:
                    data["session_id"], data["turn_id"] = match
                    op["turn_id"] = data["turn_id"]
                    _save(journal, data)
            terminal = data.get("terminal") or {}
            # A terminal receipt must belong to this operation, never a prior turn.
            op_turn = op.get("turn_id")
            if op_turn and terminal.get("turn_id") == op_turn and terminal.get("status") == "failed":
                status = self._failed_status(binding, data, api, op)
            elif op_turn and terminal.get("turn_id") == op_turn and terminal.get("status") == "completed" and (
                op.get("kind") == "start" or terminal.get("seq", 0) > op.get("start_seq", 0)
            ):
                status = "ready"
            elif data["session_id"]:
                active = _request(port, {"type": "check_active_turn", "session_id": data["session_id"]})
                turn_id = op_turn
                if turn_id:
                    if data.get("active") and active.get("turn_id") == turn_id and active.get("status") == "waiting_input":
                        if op.get("kind") == "start":
                            status = "waiting_input"
                        # A reply may have been lost before acceptance. Keep it unknown.
                    elif not active.get("turn_id") or active["turn_id"] == turn_id:
                        try:
                            status = self._stream(binding, journal, data, port, {
                                "type": "subscribe_turn", "turn_id": turn_id, "after_seq": data["seq"]})
                        except (OSError, TimeoutError, WebSocketException):
                            status = "unknown"
            terminal = data.get("terminal") or {}
            if status == "unknown" and op_turn and terminal.get("turn_id") == op_turn and terminal.get("status") == "failed":
                status = self._failed_status(binding, data, api, op)
            if status in ("ready", "waiting_input", "failed", "requires_review"):
                op.update(status=status, turn_id=data["turn_id"])
                data["keep_alive"] = False
                _save(journal, data)
            else:
                data["keep_alive"] = False
                _save(journal, data)
        elif (status == "ready" and op and op.get("turn_id") and
              (data.get("terminal") or {}).get("turn_id") == op["turn_id"] and
              (data.get("terminal") or {}).get("status") != "completed"):
            status = "requires_review"
        elif data.get("active") and data["session_id"]:
            active = _request(port, {"type": "check_active_turn", "session_id": data["session_id"]})
            if active.get("turn_id") != data["turn_id"] or active.get("status") != "waiting_input":
                status = "requires_review"
                data["active"] = None
                _save(journal, data)
        if status != "unknown":
            _clear_operation(_LIVE[str(self.root / _digest(binding))][1][2])
        return self._result(binding, journal, data, api, status, command_id=command_id)

    def recover(self, binding_id: str, *, command_id=None):
        with self._binding(binding_id) as (_, journal, data, (api, port, *_)):
            if command_id is None and data.get("authoring_build"):
                from .mastery_authoring import recover
                return recover(self, binding_id, journal, data, api)
            if command_id is None and not data.get("authoring_build"):
                empty = not data.get("path_id") and not data.get("creating") and not data.get("topic_digest")
                if data.get("authoring_version") and data.get("path_id") and not data.get("creating"):
                    topic = _http(api, "topics/" + data["path_id"])
                    empty = not topic.get("map", {}).get("modules")
                if empty:
                    result = self._result(binding_id, journal, data, api, "unknown")
                    result["authoring"] = {"status": "absent", "missing": ["build_intent"]}
                    return result
            return self._recover(binding_id, journal, data, api, port, command_id)
