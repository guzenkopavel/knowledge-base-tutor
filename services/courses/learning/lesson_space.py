"""Versioned lesson presentations. Caller owns the transaction and resource resolver.

Only an explicit freeze creates a submission receipt. Playback, selection and
observations never create attempts or submit work.
"""
import math
import time
from itertools import pairwise

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..storage import digest, uid
from . import mastery, work


def _row(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def _key(key):
    work.check(isinstance(key, str) and 0 < len(key) <= 128)


def _number(value):
    try:
        return type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        return False


def _revision(value):
    work.check(type(value) is int and value >= 1)


def _resource(resolve, db, actor, eid, ident):
    r = resolve(db, actor, eid, ident)
    work.check(isinstance(r, dict) and r.get("id") == ident and isinstance(r.get("version"), str)
               and r.get("kind") in {"text", "ruler", "graph"})
    if r["kind"] == "text":
        rows = r.get("rows", [])
        work.check(isinstance(rows, list) and 0 < len(rows) <= 500 and
                   all(isinstance(x.get("id"), str) and isinstance(x.get("text"), str) for x in rows)
                   and len({x["id"] for x in rows}) == len(rows))
    else:
        points = r.get("points", [])
        work.check(isinstance(points, list) and 2 <= len(points) <= 500 and
                   all(_number(p.get("time")) and _number(p.get("position")) for p in points)
                   and points[0]["time"] == 0
                   and all(a["time"] < b["time"] for a, b in pairwise(points)))
    return r


def _binding(db, actor, eid, lock=False):
    e, b = mastery.binding(db, actor, eid, lock=lock)
    work.check(e["stage"] != "paused" and not e["state"].get("meetingClosed"))
    work.check(b["status"] in {"ready", "waiting_input", "rejected"} and b["public_state"].get("actionId"))
    return b


def _load(db, actor, eid, ident, resolve, *, lock=False):
    b = _binding(db, actor, eid, lock)
    s = _row(db, "SELECT * FROM learning_lesson_spaces WHERE id=%s AND binding=%s"
             + (" FOR UPDATE" if lock else ""), (ident, b["id"]))
    work.check(s and s["action_id"] == b["public_state"]["actionId"])
    r = _resource(resolve, db, actor, eid, s["resource_id"])
    work.check(r["version"] == s["resource_version"])
    return s, r


def _position(state, resource, now):
    if resource["kind"] == "text":
        return None
    position = state["position"]
    if state["playing"]:
        position += max(0, now - state["startedAt"]) * state["rate"]
    return min(resource["points"][-1]["time"], max(0, position))


def _public(s, r, now=None):
    now = time.time() if now is None else now
    state = dict(s["state"])
    state["position"] = _position(state, r, now)
    if r["kind"] != "text" and state["position"] >= r["points"][-1]["time"]:
        state["playing"] = False
    state["startedAt"] = now if state["playing"] else None
    # startedAt is server time. Clients can animate locally from the returned position.
    return {"id": s["id"], "revision": s["revision"], "resourceId": r["id"],
            "resourceVersion": r["version"], "kind": r["kind"], **state,
            "resource": r, "serverTime": now}


def _previous(db, s, key, fingerprint):
    _key(key)
    old = _row(db, "SELECT fingerprint,result FROM learning_lesson_space_operations WHERE space=%s AND key=%s",
               (s["id"], key))
    if old:
        work.check(old["fingerprint"] == fingerprint)
        return old["result"]
    return None


def _remember(db, s, key, fingerprint, result):
    db.execute("INSERT INTO learning_lesson_space_operations VALUES(%s,%s,%s,%s)",
               (s["id"], key, fingerprint, Jsonb(result)))
    return result


def open(db, actor, eid, version, key, resource_id, capabilities, *, resolve, resource_version=None):
    _key(key)
    b = _binding(db, actor, eid, True)
    work.check(b["action_version"] == version)
    r = _resource(resolve, db, actor, eid, resource_id)
    work.check(resource_version is None or r["version"] == resource_version)
    work.check(isinstance(capabilities, dict) and set(capabilities) <= {"motion"}
               and type(capabilities.get("motion", False)) is bool)
    old = _row(db, """SELECT * FROM learning_lesson_spaces WHERE binding=%s AND action_id=%s
                AND resource_id=%s AND resource_version=%s FOR UPDATE""",
               (b["id"], b["public_state"]["actionId"], resource_id, r["version"]))
    fp = digest(["open", resource_id, r["version"], capabilities])
    if old:
        s = old
        if _previous(db, s, key, fp):
            return _public(s, r)
        # A device without motion must not inherit an active playback from
        # another device. Preserve the model position at the handoff.
        if not capabilities.get("motion", False) and (s["state"]["playing"] or not s["state"]["reducedMotion"]):
            state = dict(s["state"])
            state["position"] = _position(state, r, time.time())
            state.update(playing=False, startedAt=None, reducedMotion=True)
            _update(db, s, state)
    else:
        view = {"text": "text", "ruler": "ruler", "graph": "coordinate"}[r["kind"]]
        state = {"view": view, "position": None if view == "text" else 0,
                 "selection": None, "controller": "learner", "workRevision": 1,
                 "work": {"entries": {}, "selections": []}, "playing": False, "rate": 1,
                 "reducedMotion": not capabilities.get("motion", False), "startedAt": None}
        s = {"id": uid(), "revision": 1, "state": state}
        db.execute("""INSERT INTO learning_lesson_spaces
            (id,binding,action_id,resource_id,resource_version,state) VALUES(%s,%s,%s,%s,%s,%s)""",
            (s["id"], b["id"], b["public_state"]["actionId"], resource_id, r["version"], Jsonb(state)))
        db.execute("INSERT INTO learning_lesson_space_work(space,revision,content) VALUES(%s,1,%s)",
                   (s["id"], Jsonb(state["work"])))
    return _remember(db, s, key, fp, _public(s, r))


def read(db, actor, eid, instance_id, *, resolve):
    s, r = _load(db, actor, eid, instance_id, resolve)
    return _public(s, r)


def _selection(value, r):
    if value is None:
        return None
    work.check(isinstance(value, dict))
    kind = value.get("kind")
    if kind == "row":
        work.check(set(value) == {"kind", "rowId"} and r["kind"] == "text"
                   and isinstance(value["rowId"], str)
                   and value["rowId"] in {row["id"] for row in r["rows"]})
    else:
        work.check(r["kind"] != "text")
        end = r["points"][-1]["time"]
        if kind == "time":
            work.check(set(value) == {"kind", "time"} and _number(value["time"]) and 0 <= value["time"] <= end)
        elif kind == "interval":
            work.check(set(value) == {"kind", "start", "end"} and _number(value["start"])
                       and _number(value["end"]) and 0 <= value["start"] < value["end"] <= end)
        else:
            work.check(False)
    return dict(value)


def _update(db, s, state):
    s["revision"] += 1
    s["state"] = state
    db.execute("UPDATE learning_lesson_spaces SET revision=%s,state=%s WHERE id=%s",
               (s["revision"], Jsonb(state), s["id"]))


def change(db, actor, eid, instance_id, revision, key, operation, *, resolve):
    _revision(revision)
    s, r = _load(db, actor, eid, instance_id, resolve, lock=True)
    fp = digest(["change", revision, operation])
    old = _previous(db, s, key, fp)
    if old:
        return _public(s, r)
    work.check(s["revision"] == revision and isinstance(operation, dict))
    state = dict(s["state"])
    now = time.time()
    state["position"] = _position(state, r, now)
    state["playing"] = False
    state["startedAt"] = None
    typ = operation.get("type")
    fields = {"seek": {"time"}, "step": {"direction"}, "play": set(), "pause": set(),
              "view": {"view"}, "select": {"selection"}, "control": {"owner"},
              "rate": {"rate"}, "motion": {"reduced"}}
    work.check(isinstance(typ, str) and typ in fields and set(operation) == fields[typ] | {"type"})
    if typ not in {"control", "pause", "motion"}:
        work.check(state["controller"] == "learner")
    if typ in {"seek", "step", "play", "rate"}:
        work.check(r["kind"] != "text")
    if typ == "seek":
        t = operation["time"]
        work.check(_number(t) and 0 <= t <= r["points"][-1]["time"])
        state["position"] = t
    elif typ == "step":
        d = operation["direction"]
        work.check(type(d) is int and d in {-1, 1})
        times = [p["time"] for p in r["points"]]
        state["position"] = (next((t for t in times if t > state["position"]), times[-1]) if d == 1
                             else next((t for t in reversed(times) if t < state["position"]), times[0]))
    elif typ == "play":
        work.check(not state["reducedMotion"] and state["position"] < r["points"][-1]["time"])
        state.update(playing=True, startedAt=now)
    elif typ == "view":
        allowed = {"text"} if r["kind"] == "text" else {"ruler"} if r["kind"] == "ruler" else {"coordinate", "distance"}
        work.check(isinstance(operation["view"], str) and operation["view"] in allowed)
        state["view"] = operation["view"]
    elif typ == "select":
        state["selection"] = _selection(operation["selection"], r)
    elif typ == "control":
        work.check(isinstance(operation["owner"], str) and operation["owner"] in {"learner", "teacher"})
        state["controller"] = operation["owner"]
    elif typ == "rate":
        work.check(_number(operation["rate"]) and operation["rate"] in {0.5, 1})
        state["rate"] = operation["rate"]
    elif typ == "motion":
        work.check(type(operation["reduced"]) is bool)
        state["reducedMotion"] = operation["reduced"]
    _update(db, s, state)
    return _remember(db, s, key, fp, _public(s, r, now))


def observe(db, actor, eid, instance_id, revision, key, receipt, *, resolve):
    _revision(revision)
    s, r = _load(db, actor, eid, instance_id, resolve, lock=True)
    fp = digest(["observe", revision, receipt])
    old = _previous(db, s, key, fp)
    if old:
        return old
    work.check(s["revision"] == revision and isinstance(receipt, dict))
    work.check(set(receipt) <= {"kind", "view", "position", "selection", "rowIds", "mediaTime", "speechOffset"}
               and {"kind", "view", "position", "selection"} <= set(receipt))
    work.check(isinstance(receipt["kind"], str) and receipt["kind"] in {"shown", "played", "interrupted", "control"}
               and receipt["view"] == s["state"]["view"]
               and _selection(receipt["selection"], r) == s["state"]["selection"])
    pos = receipt["position"]
    work.check(pos is None if r["kind"] == "text" else
               _number(pos) and 0 <= pos <= r["points"][-1]["time"])
    rows = receipt.get("rowIds", [])
    work.check(isinstance(rows, list) and all(isinstance(x, str) for x in rows) and len(rows) == len(set(rows)) and
               set(rows) <= {x["id"] for x in r.get("rows", [])})
    for field in ("mediaTime", "speechOffset"):
        v = receipt.get(field)
        work.check(v is None or _number(v) and v >= 0)
    result = {"id": uid(), "revision": revision, **receipt}
    db.execute("INSERT INTO learning_lesson_space_observations(space,key,revision,receipt) VALUES(%s,%s,%s,%s)",
               (s["id"], key, revision, Jsonb(result)))
    return _remember(db, s, key, fp, result)


def save(db, actor, eid, instance_id, revision, key, content, *, resolve):
    _revision(revision)
    s, r = _load(db, actor, eid, instance_id, resolve, lock=True)
    fp = digest(["work", revision, content])
    old = _previous(db, s, key, fp)
    if old:
        return _public(s, r)
    work.check(s["revision"] == revision and isinstance(content, dict)
               and {"entries", "selections"} <= set(content) <= {"entries", "selections", "provenance"})
    entries, selections = content["entries"], content["selections"]
    work.check(isinstance(entries, dict) and len(entries) <= 100 and
               all(isinstance(k, str) and 0 < len(k) <= 128 and isinstance(v, str) and len(v) <= 16000
                   for k, v in entries.items()))
    work.check(isinstance(selections, list) and len(selections) <= 100)
    for selection in selections:
        work.check(selection is not None)
        _selection(selection, r)
    _provenance(db, actor, eid, content, consume=False, previous=s["state"]["work"])
    state = dict(s["state"])
    state["position"] = _position(state, r, time.time())
    state.update(playing=False, startedAt=None, work=content, workRevision=state["workRevision"] + 1)
    db.execute("INSERT INTO learning_lesson_space_work(space,revision,content) VALUES(%s,%s,%s)",
               (s["id"], state["workRevision"], Jsonb(content)))
    _update(db, s, state)
    return _remember(db, s, key, fp, _public(s, r))


def freeze(db, actor, eid, instance_id, revision, key, work_revision, *, resolve):
    _revision(revision)
    _revision(work_revision)
    s, r = _load(db, actor, eid, instance_id, resolve, lock=True)
    fp = digest(["freeze", revision, work_revision])
    old = _previous(db, s, key, fp)
    if old:
        return old
    work.check(s["revision"] == revision and s["state"]["workRevision"] == work_revision)
    content = s["state"]["work"]
    work.check(any(v.strip() for v in content["entries"].values()) or content["selections"])
    _provenance(db, actor, eid, content, consume=True)
    prior = _row(db, """SELECT receipt FROM learning_lesson_space_submissions
                 WHERE space=%s AND work_revision=%s ORDER BY key LIMIT 1""", (s["id"], work_revision))
    if prior:
        result = prior["receipt"]
    else:
        result = {"id": uid(), "instanceId": s["id"], "resourceId": r["id"],
                  "resourceVersion": r["version"], "workRevision": work_revision,
                  "work": s["state"]["work"]}
        db.execute("""INSERT INTO learning_lesson_space_submissions(space,key,work_revision,receipt)
                   VALUES(%s,%s,%s,%s)""", (s["id"], key, work_revision, Jsonb(result)))
    return _remember(db, s, key, fp, result)


def _provenance(db, actor, eid, content, *, consume, previous=None):
    """Bind dictated entries to owned drafts; only explicit submission consumes them."""
    from . import voice_mastery

    provenance = content.get("provenance", {})
    work.check(isinstance(provenance, dict) and len(provenance) <= 100)
    if not provenance:
        return
    _enrollment, binding = mastery.binding(db, actor, eid)
    state = binding["public_state"]
    seen = set()
    for entry, origin in provenance.items():
        work.check(isinstance(entry, str) and entry in content["entries"] and isinstance(origin, dict)
                   and set(origin) == {"source", "transcriptId"}
                   and isinstance(origin["source"], str) and isinstance(origin["transcriptId"], str)
                   and origin["transcriptId"] not in seen)
        seen.add(origin["transcriptId"])
        data = {"source": origin["source"], "transcriptId": origin["transcriptId"],
                "generation": binding["generation"], "actionId": state.get("actionId"),
                "questionId": state.get("questionId"), "purpose": "answer", "text": content["entries"][entry]}
        prior_origin = (previous or {}).get("provenance", {}).get(entry, {})
        retained = consume or (prior_origin.get("transcriptId") == origin["transcriptId"]
            and (prior_origin == origin and previous["entries"].get(entry) == content["entries"][entry]
                 or origin["source"] == "edited_transcript"))
        voice_mastery.validate_work_draft(db, actor, eid, binding["action_version"], data,
                                         consume=consume, retained=bool(retained))


def context(db, actor, eid, instance_id, revision, *, resolve):
    _revision(revision)
    s, r = _load(db, actor, eid, instance_id, resolve)
    work.check(s["revision"] == revision)
    state = _public(s, r)
    selection, view = state["selection"], state["view"]
    work.check(selection is not None)
    result = {"resourceId": r["id"], "resourceVersion": r["version"],
              "kind": r["kind"], "view": view, "selection": selection,
              "workRevision": state["workRevision"]}
    if selection["kind"] == "row":
        result["row"] = next(x for x in r["rows"] if x["id"] == selection["rowId"])
        entries = state["work"]["entries"]
        if selection["rowId"] in entries:
            result["learnerEntry"] = entries[selection["rowId"]]
        return result
    points = r["points"]
    values = [p["position"] for p in points]
    if view == "distance":
        distance = [0]
        for a, b in pairwise(values):
            distance.append(distance[-1] + abs(b - a))
        values = distance

    def value_at(t):
        for i, point in enumerate(points):
            if t == point["time"]:
                return values[i]
            if i and t < point["time"]:
                a, b = points[i-1]["time"], point["time"]
                return values[i-1] + (values[i] - values[i-1]) * (t - a) / (b - a)
        raise ValueError("invalid_time")

    if selection["kind"] == "time":
        times = [selection["time"]]
    else:
        start, end = selection["start"], selection["end"]
        times = [start, *(p["time"] for p in points if start < p["time"] < end), end]
    result["points"] = [{"time": t, "position": value_at(t)} for t in times]
    result.update(timeUnit="s", positionUnit="m")
    return result
