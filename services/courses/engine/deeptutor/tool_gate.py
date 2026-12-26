"""Parent-side authorization immediately before native tool execution."""
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .guard import GuardDenied

STUDY_ARGS = {
    "mastery_status": set(), "mastery_skip_question": set(),
    "mastery_quiz": {"knowledge_point_id", "question", "expected_answer", "question_type",
                     "options", "explanation", "difficulty", "questions", "presentation_id", "field_ids"},
    "mastery_grade": {"answer", "supplements_previous_answer", "answers", "question_id"},
    "mastery_assess": {"knowledge_point_id", "passed", "feedback"},
    "ask_user": {"questions"},
}
LESSON_MCP = {
    "mcp_persea_lesson_options": "options",
    "mcp_persea_lesson_present": "present",
    "mcp_persea_lesson_observe": "observe",
}


def _ticket(secret, payload):
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(signature + raw).decode()


def _unticket(secret, ticket):
    try:
        data = base64.urlsafe_b64decode(ticket)
        signature, raw = data[:32], data[32:]
        if not hmac.compare_digest(signature, hmac.new(secret.encode(), raw, hashlib.sha256).digest()):
            raise ValueError
        return json.loads(raw)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        raise GuardDenied("lesson_ticket") from exc


def _scope_ticket(server, name, args, secret):
    session, turn = args.get("_session_id"), args.get("_turn_id")
    current = getattr(server, "lesson_turn_id", "")
    seen = getattr(server, "lesson_seen_turns", set())
    if (not session or session != getattr(server, "lesson_session_id", "") or not turn
        or (current and current != turn) or (not current and turn in seen)):
        from .mastery_gateway import diagnostic
        diagnostic("lesson_ticket_denied", session_present=bool(session), turn_present=bool(turn),
                   session_matches=session == getattr(server, "lesson_session_id", ""),
                   turn_matches=not current or current == turn, seen=turn in seen)
        raise GuardDenied("lesson_turn")
    if not current:
        server.lesson_turn_id = turn
    return _ticket(secret, {"binding": server.lesson_binding, "operation": server.lesson_operation,
        "session": session, "turn": turn, "tool": name, "expires": time.monotonic() + 120,
        "nonce": secrets.token_urlsafe(24)})


def _consume_ticket(server, secret, ticket, operation, used):
    value = _unticket(secret, ticket)
    expected_tool = next((n for n, op in LESSON_MCP.items() if op == operation), None)
    if (not isinstance(value, dict) or value.get("binding") != getattr(server, "lesson_binding", None)
        or value.get("operation") != getattr(server, "lesson_operation", None)
        or value.get("session") != getattr(server, "lesson_session_id", None)
        or value.get("turn") != getattr(server, "lesson_turn_id", None)
        or value.get("tool") != expected_tool or value.get("expires", 0) < time.monotonic()
        or not value.get("nonce") or value["nonce"] in used):
        raise GuardDenied("lesson_ticket_stale")
    used.add(value["nonce"])


_VIEW_LABELS = {
    "physics.ruler@1": "Motion ruler with time and position",
    "physics.compare@1": "Compare motion graphs",
    "appsec.timeline@1": "Timeline of case events",
    "appsec.compare@1": "Compare case views",
}
_VIEW_PARTS = {
    "physics.ruler@1": ["time cursor", "ruler showing the body's coordinate"],
    "physics.compare@1": ["shared time cursor", "coordinate versus time graph",
                           "accumulated distance versus time graph"],
    "appsec.timeline@1": ["event timeline", "case view"],
    "appsec.compare@1": ["event timeline", "two case views"],
}
_PANEL_LABELS = {
    "position": "coordinate versus time graph",
    "distance": "accumulated distance versus time graph",
}
_CONTROLS = ("open", "focus", "compare", "annotate", "play", "offer_control", "clear_teacher_marks", "close")


def _alias(server, mapping, prefix, value):
    for alias, existing in mapping.items():
        if existing.get("nativeId") == value:
            return alias
    counters = getattr(server, "lesson_alias_seq", {})
    index = counters.get(prefix, 0) + 1
    counters[prefix] = index
    server.lesson_alias_seq = counters
    return f"{prefix}{index}"


def lesson_call(server, operation, args, *, model=False):
    """Translate model-local references into server-owned, revalidated commands."""
    if not isinstance(args, dict):
        raise GuardDenied("lesson_tool_arguments")
    if operation == "present" and "optionId" in args:
        if not set(args) <= {"optionId", "address", "arguments", "panels"}:
            raise GuardDenied("lesson_tool_arguments")
        alias = args["optionId"]
        if not isinstance(alias, str):
            raise GuardDenied("lesson_option_unknown")
        option = getattr(server, "lesson_refs", {}).get(alias)
        action = getattr(server, "lesson_actions", {}).get(alias)
        if option and option.get("type") == "view":
            if "arguments" in args:
                raise GuardDenied("lesson_tool_arguments")
            panels = args.get("panels")
            if panels is not None and (
                not isinstance(panels, list) or not panels or len(panels) > 2
                or any(not isinstance(p, str) or p not in option.get("panels", []) for p in panels)
                or len(set(panels)) != len(panels) or option.get("mode") != "training"
            ):
                raise GuardDenied("lesson_tool_arguments")
            args = {"contextVersion": option["contextVersion"], "requestKey": option["requestKey"],
                    "optionId": option["id"], "operation": option["operation"],
                    **({"goal": option["goal"]} if option.get("explicitGoal") else {}),
                    **({"panels": panels} if panels is not None else {}),
                    **({"address": args["address"]} if "address" in args else {})}
        elif action:
            if "panels" in args:
                raise GuardDenied("lesson_tool_arguments")
            extra = args.get("arguments") or {}
            if (not isinstance(extra, dict) or "type" in extra or "address" in extra
                or len(json.dumps(extra).encode()) > 2048):
                raise GuardDenied("lesson_tool_arguments")
            command = {"type": action["type"], **extra}
            if action["type"] == "play":
                command["deviceVersion"] = action["deviceVersion"]
            if "address" in args:
                command["address"] = args["address"]
            args = {"presentationId": action["nativeId"], "revision": action["revision"],
                    "requestKey": action["requestKey"], "operation": command}
        else:
            raise GuardDenied("lesson_option_unknown")
    elif operation == "observe":
        alias = args.get("presentationId")
        ref = getattr(server, "lesson_refs", {}).get(alias) if isinstance(alias, str) else None
        ref = ref if ref and ref.get("type") == "object" else None
        if set(args) != {"presentationId"} or not ref:
            raise GuardDenied("lesson_presentation_unknown")
        args = {"presentationId": ref["nativeId"]}
    elif operation != "options":
        raise GuardDenied("lesson_tool_arguments")
    result = _lesson_call(server, operation, args)
    scoped_goals = ({v["goalId"] for v in getattr(server, "lesson_navigation", {}).values()}
                    | set(getattr(server, "lesson_diagnostic_goals", {})))
    if (operation == "options" and args.get("goal") in scoped_goals
        and result.get("goal") != args["goal"]):
        raise GuardDenied("lesson_goal_mismatch")
    refs = getattr(server, "lesson_refs", {})
    actions = getattr(server, "lesson_actions", {})
    if operation == "options":
        refs = {k: v for k, v in refs.items() if v.get("type") == "object"
                or (result.get("options") and v.get("contextVersion") == result.get("contextVersion"))}
        if model and getattr(server, "lesson_diagnostic", False):
            server.lesson_diagnostic_selected_goal = args.get("goal")
        refs = {k: ({**v, "active": False} if v.get("type") == "object" else v)
                for k, v in refs.items()}
        actions = {}
        views = []
        for option in result.get("options", []):
            prefix = "assessment" if option.get("mode") == "assessment" else "view"
            alias = _alias(server, refs, prefix, option["id"])
            refs[alias] = {**option, "nativeId": option["id"], "type": "view",
                           "goal": result.get("goal"),
                           "explicitGoal": args.get("goal") in ({
                               v["goalId"] for v in getattr(server, "lesson_navigation", {}).values()
                           } | set(getattr(server, "lesson_diagnostic_goals", {}))),
                           "contextVersion": result["contextVersion"]}
            views.append({"id": alias, "description": _VIEW_LABELS.get(option["operation"], "Lesson view"),
                          "baseParts": _VIEW_PARTS.get(option["operation"], []),
                          "panelDescriptions": {p: _PANEL_LABELS[p] for p in option.get("panels", [])
                                                if p in _PANEL_LABELS},
                          **{k: option[k] for k in ("sourceId", "sourceTitle", "stepPurpose", "criterion", "mode", "actions", "submission", "helpAllowed",
                                                   "requiresConsent", "panels") if k in option}})
        for obj in result.get("activePresentations", []):
            alias = _alias(server, refs, "object", obj["id"])
            refs[alias] = {**obj, "nativeId": obj["id"], "type": "object", "active": True,
                           "status": "shown", "goal": result.get("goal")}
        server.lesson_active = {obj["id"] for obj in result.get("activePresentations", [])}
        server.lesson_refs, server.lesson_actions = refs, actions
        discovery = {"status": result.get("status"), "options": views, "nextOffset": result.get("nextOffset"),
                     "activePresentations": [k for k, v in refs.items() if v.get("type") == "object"
                                             and v.get("active")]}
        server.lesson_discovery = discovery
        return discovery
    if operation == "present" and result.get("status") == "queued" and "id" in result:
        ident = result["id"]
        alias = _alias(server, refs, "object", ident)
        refs[alias] = {"nativeId": ident, "type": "object", "status": "queued",
                       **({"goal": option.get("goal")} if option else {}),
                       **({"mode": option.get("mode")} if operation == "present" and option else {}),
                       **{k: result[k] for k in ("template", "parts") if k in result}}
        server.lesson_refs = refs
        return {"status": "queued", "id": alias,
                **{k: result[k] for k in ("template", "parts") if k in result}}
    if operation == "observe":
        ident = result.get("id")
        if not isinstance(ident, str) or not ident:
            raise GuardDenied("lesson_tool_result")
        alias = _alias(server, refs, "object", ident)
        control = result.get("control") or {}
        previous = refs.get(alias, {})
        refs[alias] = {**previous, "nativeId": ident, "type": "object", "status": result.get("status"),
                       "active": result.get("status") == "shown"}
        if result.get("status") == "shown":
            refs[alias].update({k: control[k] for k in ("shownParts", "lastObservation") if k in control})
            server.lesson_active = set(getattr(server, "lesson_active", ())) | {ident}
        else:
            server.lesson_active = set(getattr(server, "lesson_active", ())) - {ident}
        available = []
        actions = {k: v for k, v in actions.items() if v["nativeId"] != ident}
        if result.get("status") == "shown" and type(control.get("revision")) is int:
            for kind in _CONTROLS:
                if kind == "play" and type(control.get("deviceVersion")) is not int:
                    continue
                if not control.get("open") and kind != "open":
                    continue
                if control.get("controller") == "learner" and kind not in {"offer_control", "clear_teacher_marks"}:
                    continue
                index = getattr(server, "lesson_action_seq", 0) + 1
                server.lesson_action_seq = index
                key = f"action{index}"
                actions[key] = {"nativeId": ident, "revision": control["revision"],
                                "requestKey": result["requestKey"], "type": kind,
                                **({"deviceVersion": control["deviceVersion"]} if kind == "play" else {})}
                available.append({"id": key, "action": kind})
        server.lesson_refs, server.lesson_actions = refs, actions
        return {"id": alias, "status": result.get("status"), "control": control, "actions": available}
    return {"status": result.get("status"), **({"revision": result["revision"]} if "revision" in result else {})}


def _lesson_call(server, operation, args):
    """Authorize again at the broker, independently of tool discovery."""
    guard = getattr(server, "lesson_guard", None)
    binding = getattr(server, "lesson_binding", None)
    check_scope = getattr(server, "lesson_scope_check", None)
    if (not guard or not guard.lesson_tools or not binding
        or getattr(server, "lesson_mode", None) != "study"
        or not getattr(server, "lesson_operation", None) or not check_scope or not check_scope()):
        raise GuardDenied("lesson_tool_scope")
    fields = {
        "options": ({"goal"}, {"optionId", "offset"}),
        "present": ({"contextVersion", "requestKey", "optionId", "operation"}, {"address", "panels", "goal"}),
        "observe": ({"presentationId"}, set()),
    }
    control = operation == "present" and isinstance(args, dict) and "presentationId" in args
    diagnostic_turn = getattr(server, "lesson_diagnostic", False)
    if diagnostic_turn and (operation == "observe" or control):
        raise GuardDenied("diagnostic_scope")
    if control:
        command = args.get("operation")
        if (set(args) != {"presentationId", "revision", "requestKey", "operation"}
            or not isinstance(args["presentationId"], str) or not 0 < len(args["presentationId"]) <= 200
            or type(args["revision"]) is not int or args["revision"] < 1
            or not isinstance(args["requestKey"], str) or not 0 < len(args["requestKey"]) <= 128
            or not isinstance(command, dict) or not isinstance(command.get("type"), str)
            or command["type"] not in
            {"open", "focus", "compare", "annotate", "play", "offer_control", "clear_teacher_marks", "close"}
            or len(json.dumps(command).encode()) > 2048):
            raise GuardDenied("lesson_tool_arguments")
    if operation not in fields or not isinstance(args, dict):
        raise GuardDenied("lesson_tool_arguments")
    required, optional = fields[operation]
    if not control and (not required <= args.keys() or not args.keys() <= required | optional
        or any(not isinstance(v, str) or not 0 < len(v) <= (500 if k == "goal" else 200)
               for k, v in args.items() if k not in {"address", "offset", "panels"})
        or ("offset" in args and (type(args["offset"]) is not int or not 0 <= args["offset"] <= 10000))
        or ("address" in args and (not isinstance(args["address"], dict)
            or len(json.dumps(args["address"]).encode()) > 2048))
        or ("panels" in args and (not isinstance(args["panels"], list) or len(args["panels"]) > 2))):
        raise GuardDenied("lesson_tool_arguments")
    available = getattr(server, "lesson_available", {})
    known = getattr(server, "lesson_known", {})
    navigation = ({v["goalId"] for v in getattr(server, "lesson_navigation", {}).values()}
                  | set(getattr(server, "lesson_diagnostic_goals", {})))
    if (operation == "options" and getattr(server, "lesson_diagnostic_goals", {})
        and args.get("goal") not in getattr(server, "lesson_diagnostic_goals", {})):
        raise GuardDenied("lesson_goal_unknown")
    if operation == "options" and navigation and args.get("goal") not in navigation | {"Current lesson"}:
        raise GuardDenied("lesson_goal_unknown")
    if operation == "observe" and args["presentationId"] not in known:
        raise GuardDenied("lesson_presentation_unknown")
    if control:
        ref = known.get(args["presentationId"]) or {}
        if (ref.get("status") != "shown" or ref.get("revision") != args["revision"]
            or ref.get("requestKey") != args["requestKey"]):
            raise GuardDenied("lesson_presentation_stale")
    elif operation == "present":
        option = available.get(args["optionId"]) or {}
        if "goal" in args and (args["goal"] not in navigation or args["goal"] != option.get("goal")):
            raise GuardDenied("lesson_goal_unknown")
        if diagnostic_turn and option.get("mode") != "assessment":
            raise GuardDenied("diagnostic_scope")
        if (option.get("contextVersion") != args["contextVersion"]
            or option.get("requestKey") != args["requestKey"] or option.get("operation") != args["operation"]):
            raise GuardDenied("lesson_option_unknown")
        if "panels" in args and (option.get("mode") != "training" or not args["panels"]
            or any(not isinstance(p, str) or p not in option.get("panels", []) for p in args["panels"])
            or len(set(args["panels"])) != len(args["panels"])):
            raise GuardDenied("lesson_tool_arguments")
        if "address" in args and option.get("mode") == "assessment":
            raise GuardDenied("lesson_tool_arguments")
    guard.check(binding, "tool_execute")
    result = guard.lesson_tools(binding, "control" if control else operation, args)
    guard.check(binding, "tool_delivery")
    if not isinstance(result, dict) or len(json.dumps(result).encode()) > 60000:
        raise GuardDenied("lesson_tool_result")
    if operation == "options":
        page = result.get("options", [])
        if not isinstance(page, list) or len(page) > 8:
            raise GuardDenied("lesson_tool_result")
        if diagnostic_turn:
            page = [o for o in page if isinstance(o, dict) and o.get("mode") == "assessment"]
            result = {**result, "options": page, "activePresentations": [],
                      "status": "available" if page else "unsupported"}
        previous = {key: value for key, value in available.items()
                    if value.get("contextVersion") == result.get("contextVersion")}
        previous.update({o["id"]: {**o, "goal": result.get("goal"), "contextVersion": result.get("contextVersion")}
            for o in page if isinstance(o, dict) and isinstance(o.get("id"), str)})
        server.lesson_available = previous
        active = result.get("activePresentations", [])
        if isinstance(active, list):
            for ref in active[:16]:
                if isinstance(ref, dict) and isinstance(ref.get("id"), str):
                    known[ref["id"]] = ref
            server.lesson_known = known
    if operation == "observe" and result.get("id") == args["presentationId"]:
        known[args["presentationId"]] = result
        server.lesson_known = known
    if operation == "present" and not control and result.get("status") == "queued":
        ident = result.get("id")
        if not isinstance(ident, str) or not 0 < len(ident) <= 200:
            raise GuardDenied("lesson_tool_result")
        queued = getattr(server, "lesson_queued", {})
        queued[ident] = (server.lesson_operation, getattr(server, "lesson_turn_id", None))
        server.lesson_queued = queued
        known[ident] = {"id": ident, "status": "queued"}
        server.lesson_known = known
    if control:
        known[args["presentationId"]] = {"id": args["presentationId"], "status": "queued"}
        server.lesson_known = known
    return result


def authorize_tool(server, request):
    from .mastery_gateway import diagnostic

    def deny(reason):
        name = request.get("name")
        if name == "mastery_quiz" and getattr(server, "lesson_diagnostic", False):
            # A rejected diagnostic card cannot be repaired by buying the same
            # decision again. A new explicit command has a new operation.
            server.lesson_diagnostic_rejected = (
                getattr(server, "lesson_operation", None), getattr(server, "lesson_turn_id", None))
        diagnostic("tool_denied", tool=name if name in STUDY_ARGS else "unknown", reason=reason)
        return False

    guard = getattr(server, "lesson_guard", None)
    name, args = request.get("name"), request.get("args")
    if name == "mastery_quiz_result":
        codes = {"registered", "missing_contract", "unknown_objective", "question_type", "options",
                 "visual_unavailable", "native_refused", "already_pending", "missing_receipt",
                 "missing_link", "confirm_rejected", "exception"}
        if (not guard or not isinstance(args, dict)
            or set(args) != {"_session_id", "_turn_id", "_mastery_path_id", "code"}
            or not isinstance(args["code"], str) or args["code"] not in codes
            or args["_session_id"] != getattr(server, "lesson_session_id", None)
            or not args["_turn_id"] or args["_turn_id"] != getattr(server, "lesson_turn_id", None)
            or args["_mastery_path_id"] != getattr(server, "lesson_path_id", None)):
            return False
        diagnostic("quiz_result", reason=args["code"])
        if getattr(server, "lesson_diagnostic", False) and args["code"] != "registered":
            server.lesson_diagnostic_rejected = (
                getattr(server, "lesson_operation", None), getattr(server, "lesson_turn_id", None))
        return True
    if name == "mastery_quiz_confirm":
        candidate = getattr(server, "lesson_presentation", None)
        ref = (getattr(server, "lesson_refs", {}).get(args.get("presentation_id"), {})
               if isinstance(args, dict) and isinstance(args.get("presentation_id"), str) else {})
        if (not guard or not guard.lesson_tools or not isinstance(args, dict)
            or set(args) != {"_session_id", "_turn_id", "_mastery_path_id", "presentation_id", "question_id"}
            or not candidate or len(candidate) != 3
            or ref.get("type") != "object"
            or candidate != (ref.get("nativeId"), args["_turn_id"], getattr(server, "lesson_operation", None))
            or args["_session_id"] != getattr(server, "lesson_session_id", None)
            or args["_mastery_path_id"] != getattr(server, "lesson_path_id", None)
            or not isinstance(args["question_id"], str) or not 0 < len(args["question_id"]) <= 200):
            return deny("presentation_receipt")
        try:
            guard.check(server.lesson_binding, "tool_execute")
            confirm_check = getattr(server, "lesson_confirm_scope_check", None)
            scope_check = getattr(server, "lesson_scope_check", None)
            if not (confirm_check(args["question_id"]) if confirm_check else
                    scope_check is None or scope_check()):
                return deny("scope_changed")
        except Exception:  # noqa: BLE001 - unavailable authorization must deny the receipt
            return deny("authorization")
        server.lesson_presentation = (*candidate, args["question_id"])
        return True
    if name in LESSON_MCP or name in {"load_tools", "call_tool"}:
        if (not guard or not guard.lesson_tools or getattr(server, "lesson_mode", None) != "study"
            or not getattr(server, "lesson_operation", None) or not isinstance(args, dict)):
            return deny("tool_or_mode")
        if name in LESSON_MCP:
            if not args.get("_session_id") or not args.get("_turn_id"):
                return deny("session_or_turn")
        elif name == "load_tools":
            names = args.get("names")
            if set(args) != {"names"} or not isinstance(names, list) or not names or any(
                    not isinstance(n, str) or n not in LESSON_MCP for n in names):
                return deny("loader_names")
        elif name == "call_tool" and (set(args) != {"name", "arguments"} or args["name"] not in LESSON_MCP):
            return deny("loader_names")
        try:
            if not server.lesson_scope_check():
                return deny("scope_changed")
            guard.check(server.lesson_binding, "tool_execute")
        except Exception:  # noqa: BLE001 - fail closed
            return deny("authorization")
        return True
    if (not guard or getattr(server, "lesson_mode", None) != "study" or name not in guard.tools
        or name not in STUDY_ARGS or not isinstance(args, dict)):
        return deny("tool_or_mode")
    if not set(args) <= STUDY_ARGS[name] | {"_mastery_path_id", "_session_id", "_turn_id"}:
        unexpected = set(args) - STUDY_ARGS[name] - {"_mastery_path_id", "_session_id", "_turn_id"}
        known = {"difficulty", "visual", "completes_question_id", "pending_action", "resume_question_id",
                 "replace_question_id", "replacement_request", "include_teaching_history", "hint"}
        diagnostic("tool_arguments", tool=name, known_fields=sorted(unexpected & known),
                   other_count=len(unexpected - known))
        return deny("arguments")
    if not getattr(server, "lesson_operation", None):
        return deny("operation")
    scope_check = getattr(server, "lesson_scope_check", None)
    try:
        status_check = getattr(server, "lesson_status_scope_check", None) if name == "mastery_status" else None
        if scope_check is not None and not scope_check() and not (status_check and status_check()):
            return deny("scope_changed")
    except Exception:  # noqa: BLE001 - unavailable scope must deny execution
        return deny("scope_unavailable")
    if name != "ask_user":
        if (args.get("_mastery_path_id") != getattr(server, "lesson_path_id", None)
            or not args.get("_session_id") or not args.get("_turn_id")):
            return deny("path_or_identity")
        for field, attr in (("_session_id", "lesson_session_id"), ("_turn_id", "lesson_turn_id")):
            expected = getattr(server, attr, "")
            if expected and args[field] != expected:
                return deny("session_or_turn")
    points = getattr(server, "lesson_points", set())
    example_id = getattr(server, "lesson_example_id", None)
    if example_id and name == "mastery_quiz":
        refs = getattr(server, "lesson_refs", {})
        selected = [k for k, v in refs.items() if v.get("type") == "object"
                    and v.get("active") and v.get("nativeId") == example_id]
        if len(selected) != 1:
            return deny("selected_example_required")
        # The explicit learner action supplies the object. The model chooses
        # whether to create a card and what question to ask.
        if "presentation_id" not in args:
            args = {**args, "presentation_id": selected[0]}
        ref = refs.get(args.get("presentation_id"), {}) if isinstance(args.get("presentation_id"), str) else {}
        if (ref.get("type") != "object" or not ref.get("active")
            or ref.get("nativeId") != example_id or "questions" in args):
            return deny("selected_example_required")
    if example_id and name == "mastery_assess":
        return deny("assessment_without_answer")
    if name == "mastery_assess" and (
        getattr(server, "lesson_diagnostic", False)
        or not getattr(server, "lesson_assess_allowed", False)
        or args.get("knowledge_point_id") != getattr(server, "lesson_assess_point", None)
        or args.get("knowledge_point_id") not in points
    ):
        return deny("assessment_without_answer")
    if name == "mastery_quiz" and getattr(server, "lesson_diagnostic", False):
        refs = getattr(server, "lesson_refs", {})
        assessments = [k for k, v in refs.items() if v.get("type") == "object"
                       and v.get("mode") == "assessment"]
        if len(assessments) != 1:
            return deny("assessment_reference")
        from .mastery_gateway import _assessment_material

        # The unique, server-authorized presentation determines its fields.
        # A supplied legacy link must match exactly; a model need not repeat it.
        if "field_ids" in args:
            try:
                fields = _assessment_material(server, assessments[0])["fields"]
                ids = args["field_ids"]
                if (not isinstance(ids, list) or any(not isinstance(i, str) for i in ids)
                    or len(ids) != len(fields) or set(ids) != {f["id"] for f in fields}):
                    return deny("assessment_fields")
            except (GuardDenied, KeyError, AttributeError, TypeError):
                return deny("assessment_fields")
    elif name == "mastery_quiz" and "field_ids" in args:
        return deny("presentation_scope")
    if name == "mastery_quiz":
        point = args.get("knowledge_point_id")
        navigation = getattr(server, "lesson_navigation", {})
        if point in navigation and point != getattr(server, "lesson_native_point", None):
            refs = getattr(server, "lesson_refs", {})
            matching = [v for v in refs.values() if v.get("type") == "object"
                        and v.get("goal") == navigation[point]["goalId"]
                        and v.get("status") in {"queued", "shown"}]
            alias = args.get("presentation_id")
            if (not matching or (alias and (alias not in refs or refs[alias] not in matching))
                or (not alias and len(matching) != 1) or args.get("questions")):
                return deny("navigation_presentation")
            if not alias:
                alias = next(k for k, v in refs.items() if v is matching[0])
                args = {**args, "presentation_id": alias}
        if args.get("difficulty") not in (None, "easy", "medium", "hard"):
            return deny("difficulty")
        questions = args.get("questions")
        if questions is not None:
            leaf_fields = STUDY_ARGS["mastery_quiz"] - {"questions"}
            if (not isinstance(questions, list) or not 2 <= len(questions) <= 4 or any(
                not isinstance(q, dict) or not set(q) <= leaf_fields
                or q.get("difficulty") not in (None, "easy", "medium", "hard")
                or q.get("knowledge_point_id") not in points for q in questions
            )):
                return deny("question_points")
            if "knowledge_point_id" in args and args["knowledge_point_id"] not in points:
                return deny("point")
        elif args.get("knowledge_point_id") not in points:
            return deny("point")
    # Skipping changes a pending interaction. Only an explicit server command may allow it.
    if name == "mastery_skip_question" and not getattr(server, "lesson_allow_skip", False):
        return deny("skip")
    direct = request.get("direct", False)
    # Card answers are committed through the native direct submission path.
    # A model-authored grade must never create or overwrite learner evidence.
    if name == "mastery_grade" and not direct:
        return deny("grade_without_submission")
    if direct:
        expected = getattr(server, "lesson_card_submission", None)
        actual = {k: args[k] for k in ("question_id", "answer", "answers") if k in args}
        if name != "mastery_grade" or not expected or actual != expected:
            return deny("submission")
    try:
        guard.check(server.lesson_binding, "tool_execute")
        if name == "mastery_quiz":
            server.lesson_presentation = None
        # A model may omit the optional reference. Only the server can authorize
        # binding a newly selected assessment, and it must be unique for this
        # command and goal. Training views never acquire this authority.
        target_goal = getattr(server, "lesson_point_refs", {}).get(args.get("knowledge_point_id"))
        assessment_refs = {k: v for k, v in getattr(server, "lesson_refs", {}).items()
                           if v.get("type") == "object" and v.get("mode") == "assessment"
                           and (not v.get("goal") or v["goal"] == target_goal)}
        assessment_revision = None
        if name == "mastery_quiz" and assessment_refs:
            goal = getattr(server, "lesson_point_refs", {}).get(args.get("knowledge_point_id"))
            if len(assessment_refs) != 1 or not goal or not guard.lesson_tools:
                return deny("assessment_reference")
            receipt = guard.lesson_tools(server.lesson_binding, "assessment_question", {"goal": goal})
            alias, ref = next(iter(assessment_refs.items()))
            if (not isinstance(receipt, dict) or set(receipt) != {"status", "id", "revision"}
                or receipt["status"] != "authorized" or receipt["id"] != ref.get("nativeId")
                or type(receipt["revision"]) is not int or receipt["revision"] < 1
                or args.get("presentation_id") not in (None, "", alias) or "questions" in args):
                return deny("assessment_receipt")
            assessment_revision = receipt["revision"]
            args = {**args, "presentation_id": alias}
        if name == "mastery_quiz" and "presentation_id" in args:
            ident = args["presentation_id"]
            if ident == "":
                return True
            goal = getattr(server, "lesson_point_refs", {}).get(args.get("knowledge_point_id"))
            turn = args.get("_turn_id")
            current_turn = getattr(server, "lesson_turn_id", "")
            if (not guard.lesson_tools or not isinstance(ident, str) or not 0 < len(ident) <= 200
                or not goal
                or getattr(server, "lesson_has_pending", False)
                or args.get("_session_id") != getattr(server, "lesson_session_id", None)
                or not turn or (current_turn and turn != current_turn)
                or (not current_turn and turn in getattr(server, "lesson_seen_turns", set()))):
                return deny("assessment_question_scope")
            ref = getattr(server, "lesson_refs", {}).get(ident, {})
            native_id = ref.get("nativeId") if ref.get("type") == "object" else None
            if not native_id:
                return deny("presentation_scope")
            diagnostic_goals = getattr(server, "lesson_diagnostic_goals", {})
            selected_goal = ref.get("goal")
            if diagnostic_goals and (selected_goal not in diagnostic_goals
                or args.get("knowledge_point_id") != diagnostic_goals[selected_goal]["point"]):
                return deny("diagnostic_goal")
            result = guard.lesson_tools(server.lesson_binding, "question", {
                "presentationId": native_id, "goal": goal,
                **({"revision": assessment_revision} if assessment_revision is not None else {})})
            if result != {"id": native_id, "status": "queued"}:
                return deny("presentation_scope")
            server.lesson_turn_id = turn
            server.lesson_presentation = (native_id, args["_turn_id"], server.lesson_operation)
            server.lesson_issued_point = args.get("knowledge_point_id")
            if args.get("knowledge_point_id") in getattr(server, "lesson_navigation", {}):
                server.lesson_navigation_transition = args["knowledge_point_id"]
    except GuardDenied:
        return deny("authorization")
    except Exception:  # noqa: BLE001 - presentation authorization must fail closed
        return deny("authorization")
    if direct:
        answers = expected.get("answers") or {expected.get("question_id"): expected.get("answer")}
        server.lesson_grade_submission = {"question_id": expected.get("question_id"),
            "question_ids": list(answers), "answers": answers}
        server.lesson_grade_request_used = False
        server.lesson_card_submission = None
    diagnostic("tool_allowed", tool=name)
    return True


@contextmanager
def tool_gate(server):
    token = secrets.token_urlsafe(32)
    lesson_token = secrets.token_urlsafe(32)
    server.lesson_mcp_token = lesson_token
    used = set()
    lock = threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if (self.path == "/lesson" and self.headers.get("Authorization") == "Bearer " + lesson_token
                    and 0 < length <= 4096):
                    request = json.loads(self.rfile.read(length))
                    with lock:
                        _consume_ticket(server, lesson_token, request["ticket"], request["operation"], used)
                        reply = lesson_call(server, request["operation"], request["args"], model=True)
                    raw = json.dumps(reply, ensure_ascii=False).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(raw)
                    return
                allowed = False
                if (self.path == "/authorize" and self.headers.get("Authorization") == "Bearer " + token
                    and 0 < length <= 65536):
                    request = json.loads(self.rfile.read(length))
                    with lock:
                        allowed = authorize_tool(server, request)
                        if allowed and request.get("name") in LESSON_MCP:
                            ticket = _scope_ticket(server, request["name"], request["args"], lesson_token)
                            raw = json.dumps({"ticket": ticket}).encode()
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json")
                            self.end_headers()
                            self.wfile.write(raw)
                            return
                        if allowed and request.get("name") == "mastery_quiz":
                            candidate = getattr(server, "lesson_presentation", None)
                            alias = next((k for k, v in getattr(server, "lesson_refs", {}).items()
                                          if candidate and v.get("type") == "object"
                                          and v.get("nativeId") == candidate[0]), None)
                            raw = json.dumps({"presentation_id": alias}).encode()
                            self.send_response(200)
                            self.send_header("Content-Type", "application/json")
                            self.end_headers()
                            self.wfile.write(raw)
                            return
            except Exception:  # noqa: BLE001 - broker failures must not grant access
                allowed = False
            self.send_response(200 if allowed else 403)
            self.end_headers()
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as gate:
        thread = threading.Thread(target=gate.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield gate.server_port, token
        finally:
            gate.shutdown()
