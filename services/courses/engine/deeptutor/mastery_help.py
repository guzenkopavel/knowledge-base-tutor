"""A bounded, read-only help conversation beside a suspended native turn."""
import json

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .guard import GuardDenied
from .mastery import (
    MasteryRejected,
    _digest,
    _id,
    _name_session,
    _save,
    _visible_events,
)


def _record_result(binding, command, record):
    events = []
    if record and record["status"] == "ready":
        events.append({"event_id": _id(binding, "help_event", command), "type": "content",
                       "data": {"text": record["text"], "turn_id": _id(binding, "help_turn", command)}})
    return {"status": record["status"] if record else "absent", "events": events}


def _check(adapter):
    if adapter.guard is None or adapter.guard.purpose != "study":
        raise GuardDenied("help_not_authorized")


def _complete(adapter, binding, journal, data, command, text):
    adapter._check(binding, "help_delivery")
    if text:
        data["help_commands"][command].update(status="ready", text=text)
        _save(journal, data)


def _stream(adapter, binding, journal, data, port, command, request):
    record = data["help_commands"][command]
    text = ""
    named = False
    with connect(f"ws://127.0.0.1:{port}/ws", proxy=None, max_size=2**24, open_timeout=5) as ws:
        ws.send(json.dumps({"protocol_version": "2.0", **request}, ensure_ascii=False))
        while True:
            event = json.loads(ws.recv(timeout=200))
            if not named and event.get("session_id"):
                named = _name_session(adapter, binding, event["session_id"])
            for key in ("session_id", "turn_id"):
                if event.get(key):
                    if record.get(key) and record[key] != event[key]:
                        raise RuntimeError("help_identity_mismatch")
                    record[key] = event[key]
            if event["type"] == "content":
                text += event.get("content", "")
            elif event["type"] == "done":
                if record.get("session_id") and record.get("turn_id"):
                    _complete(adapter, binding, journal, data, command, text)
                return
            elif event["type"] == "protocol_error":
                if event.get("error_code") == "start_turn_rejected" and not event.get("turn_id"):
                    record["status"] = "rejected"
                return
            elif event["type"] in ("error", "ask_user", "wait_for_input", "tool_call"):
                return


def help_turn(adapter, binding, *, command_id, content, action_id=None, question_id=None, lesson_context=None):
    _check(adapter)
    if (not isinstance(command_id, str) or not command_id or len(command_id) > 200
        or not isinstance(content, str) or not content.strip() or len(content.encode()) > 16000):
        raise MasteryRejected("invalid_help")
    if lesson_context is not None and (not isinstance(lesson_context, dict) or
            len(json.dumps(lesson_context, ensure_ascii=False).encode()) > 8192):
        raise MasteryRejected("invalid_lesson_context")
    fp = _digest([content, action_id, question_id, lesson_context])
    with adapter._binding(binding) as (_, journal, data, (api, port, server, *_)):
        adapter._check(binding, "help")
        records = data.setdefault("help_commands", {})
        if command_id in records:
            if records[command_id]["digest"] != fp:
                raise MasteryRejected("help_command_conflict")
            return _record_result(binding, command_id, records[command_id])
        if any(r["status"] == "unknown" for r in records.values()):
            return {"status": "unknown", "events": []}
        state, _ = adapter._snapshot(binding, data, api)
        active, question = state["active_action"] or state.get("text_prompt"), state["pending_question"]
        if (not (active or question) or action_id != (active or {}).get("action_id")
            or question_id != (question or {}).get("question_id")):
            raise MasteryRejected("stale_help")
        record = records[command_id] = {"digest": fp, "status": "unknown", "action_id": action_id,
            "question_id": question_id, "submission": _id(binding, "help_submission", command_id)}
        data["exposed_sources"] = sorted(set(data.get("exposed_sources", ())) | set(adapter.guard.selected))
        _save(journal, data)
        server.lesson_mode, server.lesson_operation = "help", "help:" + command_id
        context = {"question": (question or {}).get("prompt") or (active or {}).get("prompt", ""),
                   "help_request": content, "learner_context": data.get("learner_context", {})}
        # A trailing readiness question is often preceded by the actual task.
        # Preserve the complete associated turn as context for the help request.
        turn = _id(binding, "turn", data["turn_id"]) if data.get("turn_id") else None
        teacher_text = "".join(e["data"].get("text", "") for e in _visible_events(binding, data)
                               if e["type"] == "content" and e["data"].get("turn_id") == turn)
        if teacher_text:
            context["teacher_turn"] = teacher_text[-8000:]
        if lesson_context is not None:
            context["selected_lesson_object"] = lesson_context
        request = {"type": "start_turn", "capability": "chat", "content": json.dumps(context, ensure_ascii=False),
                   "client_submission_id": record["submission"], "language": data.get("teaching_language", "ru"),
                   "reply_language_override": data.get("teaching_language", "ru"),
                   "memory_references": [], "tools": []}
        try:
            _stream(adapter, binding, journal, data, port, command_id, request)
        except (OSError, TimeoutError, WebSocketException, httpx.HTTPError):
            pass
        _save(journal, data)
        return _record_result(binding, command_id, record)


def recover_help(adapter, binding, *, command_id):
    _check(adapter)
    with adapter._binding(binding) as (_, journal, data, (api, _port, _server, *_)):
        adapter._check(binding, "help_recover")
        record = data.get("help_commands", {}).get(command_id)
        if not record or record["status"] != "unknown":
            return _record_result(binding, command_id, record)
        # Read-only recovery requires a matching submission, parent and completed trace.
        try:
            sessions = api.get(api.base_url.copy_with(path="/api/sessions"),
                               params={"limit": 200}).raise_for_status().json()["sessions"]
            matches = []
            for session in sessions:
                sid = session.get("session_id")
                if not sid or record.get("session_id") and sid != record["session_id"]:
                    continue
                messages = api.get(api.base_url.copy_with(path="/api/sessions/" + sid)).raise_for_status().json()["messages"]
                for user in messages:
                    meta = user.get("metadata") or {}
                    if user.get("role") != "user" or meta.get("client_submission_id") != record["submission"]:
                        continue
                    turn = meta.get("turn_id")
                    for answer in messages:
                        trace = answer.get("trace") or {}
                        done = [e for e in answer.get("events", []) if e.get("type") == "done"
                                and e.get("turn_id") == turn and (e.get("metadata") or {}).get("status") == "completed"
                                and (e.get("metadata") or {}).get("user_message_id") == user.get("id")
                                and (e.get("metadata") or {}).get("assistant_message_id") == answer.get("id")]
                        if (turn and answer.get("role") == "assistant" and answer.get("content") and
                            answer.get("parent_message_id") == user.get("id") and
                            trace.get("turn_id") == turn and len(done) == 1):
                            matches.append(answer["content"])
            if len(matches) == 1 and isinstance(matches[0], str):
                _complete(adapter, binding, journal, data, command_id, matches[0])
        except (OSError, TimeoutError, httpx.HTTPError, ValueError, KeyError):
            pass
        return _record_result(binding, command_id, record)


def context_for(data, commands, action_id, question_id):
    if not isinstance(commands, list) or len(commands) > 10 or len(set(commands)) != len(commands):
        raise MasteryRejected("invalid_help_context")
    result = []
    for command in commands:
        r = data.get("help_commands", {}).get(command)
        if (not r or r["status"] != "ready" or r["action_id"] != action_id or
            r["question_id"] != question_id):
            raise MasteryRejected("stale_help_context")
        result.append(r["text"])
    return result
