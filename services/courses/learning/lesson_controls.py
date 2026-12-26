"""Versioned controls for an already presented lesson object.

Callers reauthorize the presentation and its source before invoking these
functions. Learner commands require the authenticated learner route. Teacher
commands require the native command lease. Neither path writes learner work.
"""
import math
import re
import time

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..storage import digest
from . import work
from .presentation import safe_teacher_text


def _row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _address(value, data):
    work.check(isinstance(value, dict))
    if data["kind"] == "motion.linear":
        end = data["t"][-1]
        if set(value) == {"time"}:
            work.check(_number(value["time"]) and 0 <= value["time"] <= end)
        elif set(value) == {"interval"}:
            bounds = value["interval"]
            work.check(isinstance(bounds, list) and len(bounds) == 2 and all(_number(x) for x in bounds)
                       and 0 <= bounds[0] < bounds[1] <= end)
        else:
            work.check(False)
    else:
        work.check(set(value) == {"event"} and isinstance(value["event"], str)
                   and value["event"] in {event["id"] for event in data["events"]})
    return dict(value)


def _state(row):
    saved = row["control"] or {}
    initialized = "open" in saved
    return {"parts": list(saved.get("parts", []) if initialized else row["parts"]),
            "address": dict(saved.get("address", {}) if initialized else row["address"]),
            "controller": saved.get("controller", "teacher"),
            "open": saved.get("open", True), "offerControl": saved.get("offerControl", False),
            "teacherMarks": list(saved.get("teacherMarks", [])),
            "selection": saved.get("selection"), "comparison": saved.get("comparison", []),
            "position": saved.get("position", 0), "playing": saved.get("playing", False),
            "rate": saved.get("rate", 1),
            "startedAt": saved.get("startedAt"), "motion": saved.get("motion", False),
            "deviceId": saved.get("deviceId"), "deviceVersion": saved.get("deviceVersion", 1)}


def _position(state, data, now):
    if data["kind"] != "motion.linear":
        return 0
    pos = state["position"]
    if state["playing"] and state["startedAt"] is not None:
        pos += max(0, now - state["startedAt"]) * state["rate"]
    return min(data["t"][-1], max(0, pos))


def _pause_time(time_value, address, data, *, playing, controller):
    work.check(playing and controller == "learner" and data["kind"] == "motion.linear"
               and _number(time_value))
    address = _address(address, data)
    if "interval" in address:
        low, high = address["interval"]
        work.check(low <= time_value <= high)
    else:
        # A time address is the starting cursor of the playable source.
        work.check(0 <= time_value <= data["t"][-1])
    return time_value


def read(db, row, instance):
    """Project control state. Playback is bounded by the source duration."""
    state = _state(row)
    data = instance["public"]["data"]
    now = time.time()
    state["position"] = _position(state, data, now)
    if data["kind"] != "motion.linear" or state["position"] >= data["t"][-1]:
        state["playing"] = False
    state["startedAt"] = now if state["playing"] else None
    state.pop("deviceId", None)
    return {**state, "revision": row["revision"], "serverTime": now}


def _shown(db, row):
    receipts = db.execute(
        "SELECT receipt FROM learning_lesson_presentation_observations WHERE presentation=%s",
        (row["id"],),
    ).fetchall()
    parts = set()
    for (receipt,) in receipts:
        if receipt["kind"] in {"shown", "played"} and receipt["address"] == row["address"]:
            parts.update(receipt["parts"])
    work.check(set(row["parts"]) <= parts)


def delivered_marks(row, mark_ids):
    """Validate only explicitly rendered teacher marks from this revision."""
    work.check(isinstance(mark_ids, list) and all(isinstance(i, str) for i in mark_ids)
               and len(set(mark_ids)) == len(mark_ids))
    marks = {m["id"]: m for m in _state(row)["teacherMarks"] if "id" in m}
    work.check(set(mark_ids) <= marks.keys())
    return [marks[i] for i in mark_ids]


def _apply(db, row, instance, revision, key, operation, *, teacher):
    work.check(type(revision) is int and revision >= 1 and isinstance(key, str) and 0 < len(key) <= 128
               and isinstance(operation, dict))
    current = _row(db, "SELECT * FROM learning_lesson_presentations WHERE id=%s FOR UPDATE", (row["id"],))
    work.check(current and current["binding"] == row["binding"] and
               current["action_version"] == row["action_version"])
    fp = digest(["teacher" if teacher else "learner", revision, operation])
    old = _row(db, """SELECT fingerprint,result FROM learning_lesson_control_commands
                        WHERE presentation=%s AND key=%s""", (row["id"], key))
    if old:
        if old["fingerprint"] != fp:
            raise Failure(409, "key_conflict")
        # A receipt proves the old command ran. Return current control state,
        # never revive playback from its historical snapshot.
        return read(db, current, instance)
    work.check(current["revision"] == revision)
    row = current
    public = instance["public"]
    data = public["data"]
    state = _state(row)
    now = time.time()
    state["position"] = _position(state, data, now)
    # A delayed pause may arrive after the server clock has reached the end.
    # The persisted play command still proves the learner had started playback.
    was_playing = state["playing"] and data["kind"] == "motion.linear"
    if state["playing"] and data["kind"] == "motion.linear" and state["position"] < data["t"][-1]:
        state["startedAt"] = now
    else:
        state.update(playing=False, startedAt=None)
    typ = operation.get("type")
    teacher_fields = {
        "open": set(), "focus": {"address"}, "compare": {"addresses"},
        "annotate": {"address", "label"}, "play": {"deviceVersion"},
        "offer_control": set(), "clear_teacher_marks": set(), "close": set(),
    }
    learner_fields = {
        "take_control": set(), "return_control": set(), "seek": {"time"},
        "step": {"direction"}, "reset": set(), "select": {"address"},
        "play": {"deviceVersion"}, "pause": {"time"} if "time" in operation else set(),
        "device": {"deviceId", "motion"},
        "rate": {"rate"},
    }
    fields = teacher_fields if teacher else learner_fields
    work.check(isinstance(typ, str) and typ in fields and set(operation) == fields[typ] | {"type"})
    if (typ in {"focus", "compare", "take_control", "return_control", "device", "pause",
                "seek", "step", "reset"} or typ == "close" and state["controller"] == "teacher"):
        state.update(playing=False, startedAt=None)
    if teacher:
        _shown(db, row)
        if public["mode"] == "assessment":
            work.check(typ in {"open", "close", "offer_control", "clear_teacher_marks"})
    if typ == "open":
        state["open"] = True
        state["parts"] = list(row["parts"])
    elif typ == "close":
        state["open"] = False
        state["offerControl"] = False
    elif typ == "clear_teacher_marks":
        state["teacherMarks"] = []
        state["comparison"] = []
    elif typ == "offer_control":
        work.check(state["open"])
        state["offerControl"] = True
    elif typ == "take_control":
        work.check(state["open"])
        state["controller"] = "learner"
        state["offerControl"] = False
    elif typ == "return_control":
        work.check(state["controller"] == "learner")
        state["controller"] = "teacher"
        state["offerControl"] = False
    elif typ == "device":
        ident, motion = operation["deviceId"], operation["motion"]
        work.check(isinstance(ident, str) and 0 < len(ident) <= 128 and type(motion) is bool)
        if ident != state["deviceId"] or motion != state["motion"]:
            state.update(deviceId=ident, motion=motion, deviceVersion=state["deviceVersion"] + 1)
    elif typ == "pause":
        work.check(not teacher)
        if operation.get("time") is not None:
            state["position"] = _pause_time(operation["time"], row["address"], data,
                                           playing=was_playing, controller=state["controller"])
            state["address"] = {"time": state["position"]}
    elif typ == "rate":
        work.check(not teacher and state["controller"] == "learner"
                   and data["kind"] == "motion.linear"
                   and any(tool["tool"] == "time-control@1" for tool in public["tools"])
                   and _number(operation["rate"]) and operation["rate"] in {0.5, 1})
        state["rate"] = operation["rate"]
    else:
        if teacher:
            work.check(state["open"])
        if typ in {"focus", "compare", "annotate"}:
            if typ != "annotate":
                work.check(state["controller"] == "teacher")
            if typ == "compare":
                addresses = operation["addresses"]
                work.check(isinstance(addresses, list) and len(addresses) == 2)
                addresses = [_address(a, data) for a in addresses]
                work.check(addresses[0] != addresses[1])
                state["comparison"] = addresses
                mark = {"kind": typ, "addresses": addresses}
            else:
                address = _address(operation["address"], data)
                if typ == "focus":
                    state["address"] = address
                    if "time" in address:
                        state["position"] = address["time"]
                    mark = {"kind": typ, "addresses": [address]}
                else:
                    label = operation["label"]
                    work.check(isinstance(label, str) and 0 < len(label) <= 120 and label.isprintable()
                               and "<" not in label and ">" not in label
                               and safe_teacher_text(label) == label
                               and not re.search(r"\b(?:mcp_\w+|lesson_(?:options|present|observe))\b", label))
                    mark = {"kind": typ, "addresses": [address], "label": label}
            work.check(len(state["teacherMarks"]) < 32)
            mark["id"] = digest([row["id"], revision + 1, mark])
            state["teacherMarks"].append(mark)
        elif typ == "play":
            work.check(data["kind"] == "motion.linear" and state["motion"]
                       and type(operation["deviceVersion"]) is int
                       and operation["deviceVersion"] == state["deviceVersion"]
                       and state["controller"] == ("teacher" if teacher else "learner")
                       and state["position"] < data["t"][-1])
            work.check(any(tool["tool"] == "time-control@1" for tool in public["tools"]))
            state.update(playing=True, startedAt=now)
        else:
            work.check(not teacher and state["controller"] == "learner")
            if typ == "select":
                state["selection"] = None if operation["address"] is None else _address(operation["address"], data)
            elif typ == "reset":
                state.update(position=0, selection=None)
            elif typ in {"seek", "step"}:
                work.check(data["kind"] == "motion.linear")
                if typ == "seek":
                    t = operation["time"]
                    work.check(_number(t) and 0 <= t <= data["t"][-1])
                else:
                    direction = operation["direction"]
                    work.check(type(direction) is int and direction in {-1, 1})
                    times = data["t"]
                    t = (next((x for x in times if x > state["position"]), times[-1]) if direction == 1
                         else next((x for x in reversed(times) if x < state["position"]), times[0]))
                state["position"] = t
                state["address"] = {"time": t}
    revision += 1
    db.execute("UPDATE learning_lesson_presentations SET revision=%s,control=%s WHERE id=%s",
               (revision, Jsonb(state), row["id"]))
    updated = {**row, "revision": revision, "control": state}
    result = read(db, updated, instance)
    db.execute("INSERT INTO learning_lesson_control_commands VALUES(%s,%s,%s,%s)",
               (row["id"], key, fp, Jsonb(result)))
    return result


def apply(db, row, instance, revision, key, operation):
    return _apply(db, row, instance, revision, key, operation, teacher=True)


def learner(db, row, instance, revision, key, operation):
    return _apply(db, row, instance, revision, key, operation, teacher=False)
