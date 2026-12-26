"""Private, tool-free DeepTutor conversation before an enrollment exists."""
import json

import httpx
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from .guard import GuardDenied
from .mastery import MasteryRejected, _digest, _id, _name_session, _request, _save
from .mastery_gateway import valid_teaching_language


def _authorize(adapter, binding):
    if adapter.guard is None or adapter.guard.purpose != "intent" or adapter.guard.tools:
        raise GuardDenied("intent_not_authorized")
    adapter._check(binding, "intent")


def _session(binding, session_ref):
    if not isinstance(session_ref, str) or not session_ref or len(session_ref) > 500:
        raise MasteryRejected("invalid_intent_session")
    return _id(binding, "intent_session", session_ref)


def _result(data, command):
    records = data.get("intent_commands", {})
    record = records.get(command)
    messages = [{"id": r["message_id"], "command_id": key, "text": r["text"]}
                for key, r in records.items() if r.get("status") == "ready"]
    messages.sort(key=lambda m: records[m["command_id"]]["sequence"])
    return {"status": record["status"] if record else "absent",
            "state": {"messages": messages},
            "events": [m for m in messages if m["command_id"] == command]}


def _complete(binding, journal, data, command, text):
    record = data["intent_commands"][command]
    record.update(status="ready", text=text, message_id=_id(binding, "intent_message", command))
    data["keep_alive"] = False
    _save(journal, data)


def _stream(adapter, binding, journal, data, port, command, request):
    record = data["intent_commands"][command]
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
                        raise RuntimeError("intent_identity_mismatch")
                    record[key] = event[key]
            if event["type"] == "content":
                text += event.get("content", "")
            elif event["type"] == "done":
                adapter._check(binding, "intent_delivery")
                if text and record.get("session_id") and record.get("turn_id"):
                    _complete(binding, journal, data, command, text)
                return
            elif event["type"] == "protocol_error":
                if event.get("error_code") == "start_turn_rejected" and not event.get("turn_id"):
                    record["status"] = "rejected"
                    data["keep_alive"] = False
                return
            elif event["type"] in ("error", "ask_user", "wait_for_input", "tool_call"):
                return


def intent(adapter, binding, *, command_id, session_ref, content, language="ru"):
    if (not isinstance(command_id, str) or not command_id or len(command_id) > 200
        or not isinstance(content, str) or not content or len(content.encode()) > 100_000
        or not valid_teaching_language(language)):
        raise MasteryRejected("invalid_intent")
    session = _session(binding, session_ref)
    fingerprint = _digest([session, content, language])
    with adapter._binding(binding) as (_, journal, data, (_, port, server, *_)):
        _authorize(adapter, binding)
        if data.get("path_id") or data.get("creating") or data.get("topic_digest"):
            raise GuardDenied("intent_requires_private_workspace")
        if data.get("intent_session") not in (None, session):
            raise GuardDenied("intent_session_mismatch")
        records = data.setdefault("intent_commands", {})
        if command_id in records:
            if records[command_id]["digest"] != fingerprint:
                raise MasteryRejected("intent_command_conflict")
            return _result(data, command_id)
        if any(r["status"] == "unknown" for r in records.values()):
            return {"status": "unknown", "state": {"messages": []}, "events": []}
        previous = max((r for r in records.values() if r["status"] == "ready"),
                       key=lambda r: r["sequence"], default={})
        record = records[command_id] = {"digest": fingerprint, "status": "unknown",
            "sequence": len(records) + 1, "language": language,
            "submission": _id(binding, "intent_submission", command_id)}
        if previous.get("session_id"):
            record["session_id"] = previous["session_id"]
        data["intent_session"] = session
        data["keep_alive"] = True
        _save(journal, data)
        server.lesson_mode, server.lesson_operation = "intent", command_id
        server.lesson_teaching_language = language
        request = {"type": "start_turn", "capability": "chat", "content": content,
                   "client_submission_id": record["submission"], "language": language,
                   "reply_language_override": language, "memory_references": [], "tools": []}
        if record.get("session_id"):
            request["session_id"] = record["session_id"]
        try:
            _stream(adapter, binding, journal, data, port, command_id, request)
        except (OSError, TimeoutError, WebSocketException, httpx.HTTPError):
            pass
        _save(journal, data)
        return _result(data, command_id)


def recover_intent(adapter, binding, *, command_id, session_ref):
    session = _session(binding, session_ref)
    with adapter._binding(binding) as (_, journal, data, (api, port, server, *_)):
        _authorize(adapter, binding)
        if data.get("intent_session") not in (None, session):
            raise GuardDenied("intent_session_mismatch")
        record = data.get("intent_commands", {}).get(command_id)
        if not record or record["status"] != "unknown":
            return _result(data, command_id)
        # Search only this isolated native workspace. An absent row is inconclusive.
        try:
            sessions = api.get(api.base_url.copy_with(path="/api/sessions"),
                               params={"limit": 200}).raise_for_status().json()["sessions"]
            matches = []
            for row in sessions:
                sid = row.get("session_id")
                if not sid or record.get("session_id") and sid != record["session_id"]:
                    continue
                item = api.get(api.base_url.copy_with(path="/api/sessions/" + sid)).raise_for_status().json()
                messages = item.get("messages", [])
                users = [m for m in messages if m.get("role") == "user"
                         and (m.get("metadata") or {}).get("client_submission_id") == record["submission"]]
                for user in users:
                    turn = (user.get("metadata") or {}).get("turn_id")
                    def completed_answer(m, user=user, turn=turn):
                        if m.get("role") != "assistant" or not turn or not m.get("content"):
                            return False
                        # The native session API keeps the assistant turn in its
                        # trace and terminal event, while user metadata carries
                        # the submission identity.
                        terminal = [e for e in m.get("events", []) if e.get("type") == "done"
                                    and e.get("turn_id") == turn
                                    and (e.get("metadata") or {}).get("status") == "completed"
                                    and (e.get("metadata") or {}).get("user_message_id") == user.get("id")
                                    and (e.get("metadata") or {}).get("assistant_message_id") == m.get("id")]
                        return (m.get("parent_message_id") == user.get("id")
                                and (m.get("trace") or {}).get("turn_id") == turn and len(terminal) == 1)
                    answers = [m for m in messages if completed_answer(m)]
                    if len(answers) == 1:
                        matches.append((sid, turn, answers[0]["content"]))
            if len(matches) == 1 and isinstance(matches[0][2], str):
                record["session_id"], record["turn_id"], text = matches[0]
                adapter._check(binding, "intent_delivery")
                _complete(binding, journal, data, command_id, text)
            elif record.get("session_id") and record.get("turn_id"):
                active = _request(port, {"type": "check_active_turn", "session_id": record["session_id"]})
                if active.get("turn_id") == record["turn_id"] and active.get("status") == "running":
                    server.lesson_mode, server.lesson_operation = "intent", command_id
                    server.lesson_teaching_language = record.get("language", "ru")
                    _stream(adapter, binding, journal, data, port, command_id, {
                        "type": "subscribe_turn", "turn_id": record["turn_id"], "after_seq": 0})
        except (OSError, TimeoutError, WebSocketException, httpx.HTTPError, ValueError, KeyError):
            pass
        _save(journal, data)
        return _result(data, command_id)
