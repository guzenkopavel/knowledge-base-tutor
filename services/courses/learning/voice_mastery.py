"""Version-bound Voice admissions. Capture creates an editable draft only."""
import re
from secrets import compare_digest

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from ..contracts import Failure
from ..http.auth import authorize, require
from ..interaction import live_enabled, live_url, ticket
from ..storage import connect, digest, uid
from . import intents, mastery, work
from .presentation import safe_intent_text, safe_teacher_text


def _one(db, sql, args):
    with db.cursor(row_factory=dict_row) as cur:
        return cur.execute(sql, args).fetchone()


def _enabled():
    import os
    if not live_enabled() or not os.getenv("COURSES_VOICE_SECRET"):
        raise Failure(503, "unavailable")
    if os.getenv("COURSES_LEARNING_READONLY") == "1":
        raise Failure(409, "paused")


def _scope(db, actor, kind, target, version, data, *, lock=False):
    require(authorize(db, *actor.owner, actor.revision), "learn")
    if kind == "intent":
        row = intents._owner(db, actor, target, lock=lock)
        v = intents._version(db, target, row["version"])
        work.check(row["version"] == version and v["status"] in {"draft", "ready", "waiting_input"})
        work.check(not _selected(db, target))
        return {"version": version, "purpose": "intent", "generation": None,
                "actionId": None, "questionId": None}
    if kind != "mastery":
        raise Failure(422, "invalid_input")
    from .mastery_guard import visible

    work.check(visible(actor, target))
    _e, b = mastery.binding(db, actor, target, lock=lock)
    work.check(_valid_binding(b))
    work.check(_e["stage"] != "paused" and not _e["state"].get("meetingClosed")
               and not _e["state"].get("changeBoundary"))
    p = b["public_state"]
    work.check(b["generation"] == data["generation"] and b["action_version"] == version
               and b["status"] in {"ready", "waiting_input", "rejected"})
    purpose = data["purpose"]
    active = (b["snapshot"] or {}).get("state", {}).get("active_action")
    work.check(data.get("actionId") == p.get("actionId"))
    if purpose == "answer":
        work.check(p.get("questionId") and data.get("questionId") == p["questionId"])
    elif purpose == "reply":
        work.check(active and p.get("actionId") and not p.get("questionId")
                   and data.get("questionId") is None)
    elif purpose == "message":
        work.check(not active and not p.get("questionId") and data.get("questionId") is None)
    elif purpose == "help":
        text_prompt = (b["snapshot"] or {}).get("state", {}).get("text_prompt")
        work.check(mastery._can_ask_help(db, actor, _e, b)
                   and p.get("actionId") and (active or p.get("questionId") or text_prompt)
                   and data.get("questionId") == p.get("questionId"))
        if _e["state"].get("attempt"):
            from . import training_consent

            attempt = work.active(db, _e, _e["state"]["attempt"])
            work.check(training_consent.allowed(db, actor, b, attempt))
    else:
        raise Failure(422, "invalid_input")
    return {"version": version, "purpose": purpose, "generation": b["generation"],
            "actionId": p.get("actionId"), "questionId": data.get("questionId")}


def _valid_binding(binding):
    snapshot = binding.get("snapshot") or {}
    return bool(binding["status"] in {"ready", "waiting_input", "rejected"}
                and snapshot and mastery.valid_map(binding["topic"], snapshot.get("state") or {}))


def _selected(db, intent):
    return db.execute("""SELECT 1 FROM learning_intent_selections WHERE intent=%s
        AND status IN ('queued','preparing','unknown','active') LIMIT 1""", (intent,)).fetchone() is not None


def _issue(db, actor, kind, target, version, key, data, session_hash):
    _enabled()
    work.check(data.get("consent") is True and bool(session_hash))
    session = db.execute("""SELECT app_id,tenant_id,subject_id,revision FROM sessions
        WHERE session_hash=%s AND expires>now() FOR SHARE""", (session_hash,)).fetchone()
    if not session or tuple(session[:3]) != tuple(actor.owner) or session[3] != actor.revision:
        raise Failure(403, "action_denied")
    scope = _scope(db, actor, kind, target, version, data, lock=True)
    fp = digest([kind, target, scope])
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 17))", (session_hash + key,))
    old = _one(db, """SELECT *,expires>clock_timestamp() AS valid FROM learning_mastery_voice_grants
                    WHERE session_hash=%s AND request_key=%s""", (session_hash, key))
    if old:
        if old["fingerprint"] != fp:
            raise Failure(409, "key_conflict")
        work.check(old["valid"] and not old["closed"] and not old["opened"])
        grant = old
    else:
        db.execute("""UPDATE learning_mastery_voice_grants SET closed=true,active_turn=NULL
                   WHERE target_kind=%s AND target_id=%s AND NOT closed""", (kind, target))
        cid = kind + "-" + uid()
        rev = digest([kind, target, scope, cid])
        grant = _one(db, """INSERT INTO learning_mastery_voice_grants
            (call_id,target_kind,target_id,session_hash,request_key,fingerprint,scope,scope_rev)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
            (cid, kind, target, session_hash, key, fp, Jsonb(scope), rev))
    return {"callId": grant["call_id"], "ticket": ticket(grant["call_id"]), "url": live_url(),
            "expiresAt": grant["expires"].isoformat()}


def issue_mastery(db, actor, eid, version, key, data, session_hash):
    return _issue(db, actor, "mastery", eid, version, key, data, session_hash)


def issue_intent(db, actor, ident, version, key, data, session_hash):
    return _issue(db, actor, "intent", ident, version, key, data, session_hash)


def _current_scope(db, actor, kind, target):
    if kind == "intent":
        row = intents._owner(db, actor, target)
        version = row["version"]
        return _scope(db, actor, kind, target, version, {})
    _e, b = mastery.binding(db, actor, target)
    return b["action_version"], b


def _chunks(source, text, *, sentences=False):
    """Preserve code-point offsets while exposing individual sentences to replay."""
    boundaries = []
    if sentences:
        # A decimal separator has no following whitespace. Keep closing quotes
        # and whitespace with the sentence so concatenation reproduces the text.
        for match in re.finditer(r"""[.!?…][»”"'’)]*\s+|\n+""", text):
            prefix = text[:match.start() + 1]
            if text[match.start()] == "." and re.search(r"(?<![\w/])[A-Za-zА-Яа-я]\.$", prefix):
                continue
            boundaries.append(match.end())
    boundaries.append(len(text))
    start = 0
    for boundary in boundaries:
        while start < boundary:
            end = min(start + 1000, boundary)
            if end < boundary:
                space = text.rfind(" ", start + 300, end)
                if space > start:
                    end = space + 1
            yield source, start, end, text[start:end]
            start = end


def _speech_items(db, actor, kind, target, *, authorized=False):
    """Only the same public projection shown to the learner can be spoken."""
    if kind == "intent":
        owner = intents._owner(db, actor, target)
        v = intents._version(db, target, owner["version"])
        version = owner["version"]
        if v["status"] not in {"ready", "waiting_input"} or _selected(db, target):
            return []
        items = [(digest([target, version, i]), safe_intent_text(m.get("text", "")))
                 for i, m in enumerate(v["messages"]) if m.get("role") == "teacher"]
        generation = None
        actions = {}
    elif kind == "mastery":
        from .mastery_guard import visible
        if not authorized and not visible(actor, target):
            return []
        enrollment, binding = mastery.binding(db, actor, target)
        if (not _valid_binding(binding) or enrollment["stage"] == "paused" or enrollment["state"].get("meetingClosed")
                or enrollment["state"].get("changeBoundary")):
            return []
        p = mastery.public(db, actor, target)
        if p["status"] not in {"ready", "waiting_input", "rejected"}:
            return []
        version, generation = p["version"], p["generation"]
        items = [(m["id"], safe_teacher_text(m["text"])) for m in p["messages"]
                 if m["role"] == "teacher"]
        actions = {m["id"]: m.get("actionId") for m in p["messages"] if m["role"] == "teacher"}
        if p["actionId"] and p["prompt"]:
            items.append((p["actionId"], safe_teacher_text(p["prompt"])))
            actions[p["actionId"]] = p["actionId"]
    else:
        raise Failure(422, "invalid_input")
    result = []
    for source, text in dict(items).items():
        for _, start, end, chunk in _chunks(source, text, sentences=kind == "mastery"):
            if not any(c.isalnum() for c in chunk):
                continue
            ident = digest([target, source, start, end, chunk])
            result.append({"deliveryId": ident, "contentRev": digest([target, version, generation, ident, chunk]),
                           "text": chunk, "fragmentId": source, "from": start, "to": end,
                           "fragmentText": text,
                           "actionId": actions.get(source)})
    return result


def speeches(db, actor, kind, target):
    return [{k: item[k] for k in ("deliveryId", "contentRev", "text")}
            for item in _speech_items(db, actor, kind, target)]


def _projection_snapshot(item):
    # This is the already-safe public speech projection, never a private key
    # or source. Preserve it to interpret historical offsets after a revision.
    return {"fragmentId": item["fragmentId"], "actionId": item["actionId"],
            "from": item["from"], "length": len(item["text"]), "text": item["fragmentText"]}


def projection(db, actor, kind, target, *, delivery_id, content_rev=None):
    for item in speeches(db, actor, kind, target):
        if item["deliveryId"] == delivery_id and (content_rev is None or item["contentRev"] == content_rev):
            return {"status": "accepted", "text": item["text"], "contentRev": item["contentRev"],
                    "protected": True}
    return {"status": "stale"}


def receipts(db, actor, kind, target):
    """Confirmed playback prefixes only. Missing cursors remain unknown."""
    if kind == "mastery":
        from .mastery_guard import visible

        if not visible(actor, target):
            return []
        enrollment, binding = mastery.binding(db, actor, target)
        if (not _valid_binding(binding) or enrollment["stage"] == "paused" or enrollment["state"].get("meetingClosed")
            or enrollment["state"].get("changeBoundary")):
            return []
        generation = binding["generation"]
    else:
        generation = None
    items = {item["deliveryId"]: item for item in _speech_items(db, actor, kind, target)}
    result = []
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""SELECT o.*,g.scope FROM learning_mastery_voice_outputs o
            JOIN learning_mastery_voice_grants g USING(call_id)
            WHERE g.target_kind=%s AND g.target_id=%s ORDER BY g.created,o.request_id""",
            (kind, target)).fetchall()
    for row in rows:
        item = row.get("projection_snapshot")
        if kind == "mastery" and row["scope"]["generation"] != generation:
            continue
        if kind != "mastery" and row["delivery_id"] not in items:
            continue
        if item is None:
            current = items.get(row["delivery_id"])
            if not current or current["contentRev"] != row["content_rev"]:
                continue
            item = _projection_snapshot(current)
        heard = row["span_end"] > 0
        if not row["last_seq"]:
            continue
        status = ("unknown" if row.get("termination") == "revoked"
                  else "delivered" if row["terminal"] and row["span_end"] == item["length"]
                  else "interrupted" if row["terminal"] else "unknown")
        result.append({"deliveryId": row["request_id"], "speechId": row["delivery_id"],
            "actionId": item.get("actionId"), "sequence": row["last_seq"], "channel": "voice",
            "kind": "interrupted" if status == "interrupted" else "played",
            "fragmentId": item["fragmentId"], "from": item["from"],
            "to": item["from"] + row["span_end"], "heard": heard, "status": status})
    return result


def reconcile_assistance(db, actor, eid, attempt):
    """A missing receipt or a completed explanation has unknown relevance.

    A confirmed stop before any complete phrase supplies no evidence of
    substantive delivery. Never infer criterion-level assistance from PCM.
    """
    from . import assistance
    from .mastery_guard import visible

    work.check(visible(actor, eid))
    items = {i["deliveryId"]: i for i in _speech_items(db, actor, "mastery", eid)}
    _enrollment, binding = mastery.binding(db, actor, eid)
    scope = binding["public_state"]
    action, question = scope.get("actionId"), scope.get("questionId")
    if not action:
        return
    with db.cursor(row_factory=dict_row) as cur:
        rows = cur.execute("""SELECT o.*,g.scope FROM learning_mastery_voice_outputs o
            JOIN learning_mastery_voice_grants g USING(call_id)
            WHERE g.target_kind='mastery' AND g.target_id=%s""", (eid,)).fetchall()
    for row in rows:
        item = row.get("projection_snapshot")
        if not item:
            current = items.get(row["delivery_id"])
            if current and current["contentRev"] == row["content_rev"]:
                item = _projection_snapshot(current)
        if (row["scope"]["generation"] != binding["generation"] or row["scope"]["actionId"] != action):
            continue
        # Old outputs without a verified projection cannot establish what was
        # heard. Preserve uncertainty when playback may have occurred.
        if (not isinstance(item, dict) or not isinstance(item.get("fragmentId"), str)
            or type(item.get("from")) is not int or type(item.get("length")) is not int
            or item["from"] < 0 or item["length"] < 1):
            if not row["terminal"] or row["span_end"] > 0:
                assistance.record(db, actor, eid, attempt, row["delivery_id"], None, None)
            continue
        if item.get("actionId") != action:
            continue
        text = item.get("text")
        start = item["from"]
        if (not isinstance(text, str) or start < 0 or start + item["length"] > len(text)
            or digest([eid, row["scope"]["version"], row["scope"]["generation"], row["delivery_id"],
                       text[start:start + item["length"]]]) != row["content_rev"]):
            text = None
        end = start + row["span_end"]
        if item["fragmentId"] in {action, question}:
            assistance.question_delivery(db, actor, eid, attempt, item["fragmentId"], text, start, end)
            if not row["terminal"] or row.get("termination") == "revoked":
                assistance.question_delivery(db, actor, eid, attempt, item["fragmentId"], text, None, None)
            continue
        if end > start:
            assistance.record(db, actor, eid, attempt, item["fragmentId"], start, end, text=text,
                              complete=bool(row["terminal"] and end == len(text or "")))
            help_message = scope.get("helpMessages", {}).get(item["fragmentId"])
            if (help_message and isinstance(help_message.get("command"), str)
                    and isinstance(text, str) and end <= len(text)):
                work.assistance_source(db, attempt, {
                    "channel": "voice", "call": row["call_id"], "request": row["request_id"],
                    "sequence": row["last_seq"], "fragment": item["fragmentId"],
                    "command": help_message["command"], "from": start, "to": end,
                })
        if not row["terminal"] or row.get("termination") == "revoked":
            assistance.record(db, actor, eid, attempt, item["fragmentId"], None, None)


def _output(db, actor, grant, event, kind, *, historical=False):
    call, request, seq = grant["call_id"], event["requestId"], event["seq"]
    output = _one(db, """SELECT * FROM learning_mastery_voice_outputs
        WHERE call_id=%s AND request_id=%s FOR UPDATE""", (call, request))
    if output and (output["playback_id"], output["delivery_id"], output["content_rev"]) != (
        event["playbackId"], event["deliveryId"], event["contentRev"]
    ):
        return {"status": "stale"}
    snapshot = output.get("projection_snapshot") if output else None
    if historical and (kind not in {"playback", "interrupted"} or not snapshot or not output):
        return {"status": "stale"}
    # A previously issued projection is immutable and bound to this grant.
    # The caller has reauthorized the grant and its current generation/version
    # before every packet. Reuse its verified text rather than rebuilding the
    # entire transcript and rechecking Library once per 100 ms frame.
    if snapshot:
        start, length, fragment = snapshot.get("from"), snapshot.get("length"), snapshot.get("text")
        if (type(start) is not int or type(length) is not int or not isinstance(fragment, str)
            or start < 0 or length < 1):
            return {"status": "stale"}
        text = fragment[start:start + length]
        if len(text) != length or digest([
            grant["target_id"], grant["scope"]["version"], grant["scope"]["generation"],
            event["deliveryId"], text
        ]) != event["contentRev"]:
            return {"status": "stale"}
        reply = {"status": "accepted", "text": text, "contentRev": event["contentRev"], "protected": True}
    else:
        if kind != "speak" or output:
            return {"status": "stale"}
        item = next((item for item in _speech_items(
            db, actor, grant["target_kind"], grant["target_id"], authorized=True
        ) if item["deliveryId"] == event["deliveryId"] and item["contentRev"] == event["contentRev"]), None)
        if not item:
            return {"status": "stale"}
        reply = {"status": "accepted", "text": item["text"], "contentRev": item["contentRev"], "protected": True}
    old = db.execute("""SELECT fingerprint FROM learning_mastery_voice_output_events
        WHERE call_id=%s AND request_id=%s AND seq=%s""", (call, request, seq)).fetchone()
    fp = digest(event)
    if old:
        if old[0] != fp:
            return {"status": "stale"}
        return reply if kind == "speak" else {"status": "duplicate"}
    if historical and output["terminal"] and output.get("termination") != "revoked":
        return {"status": "stale"}
    if kind == "speak":
        if output:
            if output["terminal"]:
                return {"status": "stale"}
            # Reauthorization has already happened. No new playback event is
            # created for a packet-level fence. Retain the sequence fingerprint
            # so it cannot be reused for a different event.
            db.execute("INSERT INTO learning_mastery_voice_output_events VALUES(%s,%s,%s,%s)",
                       (call, request, seq, fp))
            return reply
        db.execute("""INSERT INTO learning_mastery_voice_outputs
            (call_id,request_id,playback_id,delivery_id,content_rev,projection_snapshot)
            VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (call, request, event["playbackId"], event["deliveryId"], event["contentRev"],
             Jsonb(_projection_snapshot(item))))
    output = _one(db, """SELECT * FROM learning_mastery_voice_outputs
        WHERE call_id=%s AND request_id=%s FOR UPDATE""", (call, request))
    if not output or (output["terminal"] and not historical) or seq <= output["last_seq"] or (
        output["playback_id"], output["delivery_id"], output["content_rev"]
    ) != (event["playbackId"], event["deliveryId"], event["contentRev"]):
        return {"status": "stale"}
    if kind == "interrupted":
        db.execute("""UPDATE learning_mastery_voice_outputs SET terminal=true,termination='interrupted',last_seq=%s
                   WHERE call_id=%s AND request_id=%s""", (seq, call, request))
    elif kind == "playback":
        segment, samples, total = event["segment"], event["playedSamples"], event["totalSamples"]
        start, end = event["spanStart"], event["spanEnd"]
        if (event["sampleRate"] != 24000 or not 0 < total <= 2400 or
            segment != output["segment"] or not output["played"] < samples <= total or
            output["total_samples"] not in (None, total) or start != output["span_end"] or
            not start <= end <= len(reply["text"]) or (samples < total and end != start) or
            (event["complete"] and (samples != total or end != len(reply["text"])))):
            return {"status": "stale"}
        done = samples == total
        db.execute("""UPDATE learning_mastery_voice_outputs SET segment=%s,played=%s,
            total_samples=%s,span_start=%s,span_end=%s,terminal=%s,termination=%s,last_seq=%s
            WHERE call_id=%s AND request_id=%s""",
            (segment + int(done), 0 if done else samples, None if done else total,
         start, end, event["complete"] or historical,
         "complete" if event["complete"] else "revoked" if historical else None, seq, call, request))
    db.execute("""INSERT INTO learning_mastery_voice_output_events VALUES(%s,%s,%s,%s)""",
               (call, request, seq, fp))
    return reply if kind == "speak" else {"status": "accepted"}


def _session_actor(db, g):
    session = db.execute("""SELECT s.app_id,s.tenant_id,s.subject_id,s.revision
        FROM sessions s JOIN accounts a USING(app_id,tenant_id,subject_id)
        WHERE s.session_hash=%s AND s.expires>now() AND s.revision=a.revision AND NOT a.revoked
        FOR SHARE OF s""", (g["session_hash"],)).fetchone()
    if not session:
        raise Failure(403, "action_denied")
    actor = authorize(db, *session)
    require(actor, "learn")
    return actor


def _validate_grant(db, g, *, lock=False):
    actor = _session_actor(db, g)
    scope = g["scope"]
    current = _scope(db, actor, g["target_kind"], g["target_id"], scope["version"],
                     {**scope, "generation": scope["generation"]}, lock=lock)
    work.check(current == scope)
    return actor


def _late_output(db, original, event, kind):
    """Accept historical playback metadata without renewing any speech authority."""
    if kind not in {"playback", "interrupted"} or original["target_kind"] != "mastery":
        raise Failure(403, "action_denied")
    actor = _session_actor(db, original)
    enrollment = work.owner(db, actor, original["target_id"], write=True)
    scope = original["scope"]
    binding = _one(db, """SELECT id FROM learning_mastery_bindings
        WHERE enrollment=%s AND generation=%s AND account_revision=%s""",
        (enrollment["id"], scope["generation"], actor.revision))
    work.check(binding and event["scopeRev"] == original["scope_rev"]
               and event["generation"] == scope["generation"])
    grant = _one(db, """SELECT * FROM learning_mastery_voice_grants
        WHERE call_id=%s FOR UPDATE""", (original["call_id"],))
    work.check(grant and all(grant[k] == original[k] for k in
               ("session_hash", "target_kind", "target_id", "scope", "scope_rev")))
    # Expiry does not fire the closing trigger. The validated historical
    # cursor fences the output in _output; an invalid event must not mutate it.
    result = _output(db, actor, grant, event, kind, historical=True)
    if result["status"] == "accepted":
        _reconcile_output(db, grant, event, kind, binding["id"])
    return result


def _reconcile_output(db, grant, event, kind, binding_id=None):
    if grant["target_kind"] != "mastery" or kind not in {"playback", "interrupted"}:
        return
    if kind == "playback" and event["spanEnd"] == event["spanStart"] and not event["complete"]:
        return
    row = _one(db, """SELECT projection_snapshot FROM learning_mastery_voice_outputs
        WHERE call_id=%s AND request_id=%s""", (grant["call_id"], event["requestId"]))
    snapshot = (row or {}).get("projection_snapshot") or {}
    action = snapshot.get("actionId")
    if not isinstance(action, str) or not action:
        return
    if not binding_id:
        b = db.execute("""SELECT id FROM learning_mastery_bindings WHERE enrollment=%s
            AND generation=%s""", (grant["target_id"], grant["scope"]["generation"])).fetchone()
        binding_id = b[0] if b else None
    if binding_id:
        from . import meeting_review

        meeting_review.reconcile(db, binding_id, action)


def receive(event):
    _enabled()
    with connect() as db:
        sql = """SELECT *,expires>clock_timestamp() AS valid FROM learning_mastery_voice_grants
                     WHERE call_id=%s"""
        g = _one(db, sql, (event["callId"],))
        kind = event["type"].split(".")[-1]
        if not g:
            raise Failure(403, "action_denied")
        if g["closed"] or not g["valid"]:
            return _late_output(db, g, event, kind)
        # Match issuance and submission lock order: target, then admission.
        try:
            actor = _validate_grant(db, g, lock=True)
        except Failure:
            return _late_output(db, g, event, kind)
        original = g
        g = _one(db, sql + " FOR UPDATE", (event["callId"],))
        if not g:
            raise Failure(403, "action_denied")
        if g["closed"] or not g["valid"]:
            return _late_output(db, original, event, kind)
        work.check(all(g[k] == original[k] for k in
                       ("session_hash", "target_kind", "target_id", "scope", "scope_rev")))
        lease = {"status": "accepted", "generation": g["scope"]["generation"] or 0,
                 "scopeRev": g["scope_rev"], "deliveryId": g["call_id"]}
        if kind == "open":
            if g["opened"] or not compare_digest(ticket(g["call_id"]), event["ticket"]):
                raise Failure(403, "action_denied")
            db.execute("""UPDATE learning_mastery_voice_grants SET opened=true,
                       expires=now()+interval '30 minutes' WHERE call_id=%s""", (g["call_id"],))
            return lease
        if not g["opened"] or event["scopeRev"] != g["scope_rev"] or event["generation"] != lease["generation"]:
            raise Failure(403, "action_denied")
        if kind in {"speak", "playback", "interrupted"}:
            result = _output(db, actor, g, event, kind)
            if result["status"] == "accepted":
                _reconcile_output(db, g, event, kind)
            return result
        if event["deliveryId"] != g["call_id"]:
            return {"status": "stale"}
        seq = event["seq"]
        fp = digest(event)
        if seq <= g["seq"]:
            old = db.execute("SELECT fingerprint FROM learning_mastery_voice_events WHERE call_id=%s AND seq=%s",
                             (g["call_id"], seq)).fetchone()
            return {"status": "duplicate" if old and old[0] == fp else "stale"}
        if seq != g["seq"] + 1:
            return {"status": "stale"}
        active, rev = g["active_turn"], g["input_rev"]
        result = {"status": "accepted"}
        if kind == "start":
            if active or event["inputRev"] != 0:
                return {"status": "stale"}
            active, rev = event["turnId"], 0
        elif kind in {"partial", "final"}:
            if active != event["turnId"] or event["inputRev"] != rev + 1:
                return {"status": "stale"}
            rev = event["inputRev"]
            if kind == "final":
                active = None
                if event["author"] == "verified" and event["text"].strip():
                    db.execute("""INSERT INTO learning_mastery_voice_drafts
                        (id,call_id,turn_id,input_rev,transcript,uncertain) VALUES(%s,%s,%s,%s,%s,%s)""",
                        (uid(), g["call_id"], event["turnId"], rev, event["text"].strip(),
                         event["end"] != "complete"))
                    result = {"status": "review", "intent": "clarify" if event["end"] != "complete" else "answer",
                              "turnId": event["turnId"], "inputRev": rev, "text": event["text"].strip()}
                else:
                    result = {"status": "review", "intent": "ignore"}
        elif kind == "closed":
            active = None
        elif kind != "lease":
            return {"status": "stale"}
        db.execute("""INSERT INTO learning_mastery_voice_events VALUES(%s,%s,%s)""", (g["call_id"], seq, fp))
        db.execute("""UPDATE learning_mastery_voice_grants SET seq=%s,active_turn=%s,input_rev=%s,
                   closed=%s WHERE call_id=%s""", (seq, active, rev, kind == "closed", g["call_id"]))
        return lease if kind == "lease" else result


def read_draft(db, actor, kind, target):
    if kind == "intent":
        owner = intents._owner(db, actor, target)
        if _selected(db, target):
            return {"draft": None}
        version, generation = owner["version"], None
    elif kind == "mastery":
        from .mastery_guard import visible

        if not visible(actor, target):
            return {"draft": None}
        e, b = mastery.binding(db, actor, target)
        version, generation = b["action_version"], b["generation"]
    else:
        raise Failure(422, "invalid_input")
    d = _one(db, """SELECT d.*,g.scope FROM learning_mastery_voice_drafts d
        JOIN learning_mastery_voice_grants g USING(call_id)
        WHERE g.target_kind=%s AND g.target_id=%s AND (g.scope->>'version')::bigint=%s
        ORDER BY d.created DESC,d.id DESC LIMIT 1""", (kind, target, version))
    if not d or d["scope"]["generation"] != generation:
        return {"draft": None}
    s = d["scope"]
    draft = {"id": d["id"], "callId": d["call_id"], "turnId": d["turn_id"],
        "inputRev": d["input_rev"], "text": d["transcript"], "uncertain": d["uncertain"],
        "purpose": s["purpose"], "generation": s["generation"], "version": s["version"],
        "actionId": s["actionId"], "questionId": s["questionId"]}
    if (kind == "mastery" and s["purpose"] == "answer" and e["state"].get("attempt")
        and s["actionId"] == b["public_state"].get("actionId")
        and s["questionId"] == b["public_state"].get("questionId")):
        attempt = _one(db, """SELECT subject_type,criteria FROM learning_attempts
            WHERE id=%s AND enrollment=%s AND NOT closed""", (e["state"]["attempt"], target))
        if attempt and attempt["subject_type"] == "motion.v1":
            from .motion_speech import distance_candidate, interval_candidate

            criteria = attempt["criteria"]
            candidate = interval_candidate(d["transcript"]) if "stop" in criteria else None
            part = "stop" if candidate else None
            if not candidate and "distance" in criteria:
                # A bare length could also be displacement in a composite form.
                candidate = distance_candidate(d["transcript"], require_label="displacement" in criteria)
                part = "distance" if candidate else None
            if candidate:
                draft.update(suggestedText=candidate, suggestedPartId=part)
    return {"draft": draft}


def confirm(db, actor, kind, target, version, data):
    """Consume a transcript only on an explicit, versioned user submission.

    Call inside the same transaction as the operation, after its idempotency
    lookup. A failed operation rolls the consumption back.
    """
    source, ident = data.get("source", "text"), data.get("transcriptId")
    if source == "text":
        work.check(not ident)
        return None
    work.check(source in {"voice_transcript", "edited_transcript"} and ident)
    current = read_draft(db, actor, kind, target)["draft"]
    work.check(current and current["id"] == ident and current["version"] == version)
    if kind == "mastery":
        work.check(all(data.get(k) == current[k] for k in
                       ("generation", "purpose", "actionId", "questionId")))
        _scope(db, actor, kind, target, version, data)
    else:
        _scope(db, actor, kind, target, version, {})
    if source == "voice_transcript":
        work.check(not current["uncertain"] and data["text"] == current["text"]
                   and not data.get("answers"))
    work.check(bool(data.get("text", "").strip() or data.get("answers")))
    fp = digest([kind, target, version, data])
    prior = db.execute("""SELECT fingerprint FROM learning_mastery_voice_confirmations
                       WHERE draft_id=%s""", (ident,)).fetchone()
    if prior:
        work.check(prior[0] == fp)
    else:
        db.execute("""INSERT INTO learning_mastery_voice_confirmations(draft_id,fingerprint,source)
                   VALUES(%s,%s,%s)""", (ident, fp, source))
    return {"transcriptId": ident, "source": source}


def _retained_confirmation(db, actor, eid, version, data, scope, work_ref, fingerprint):
    """Reuse only the unchanged saved field of a proven pre-start refusal."""
    if not work_ref or len(work_ref) != 3:
        return False
    attempt, revision, part = work_ref
    saved = _one(db, """SELECT w.parts,p.provenance FROM learning_work w
        JOIN learning_presentation_work p ON (p.attempt,p.revision)=(w.attempt,w.revision)
        JOIN learning_attempts a ON a.id=w.attempt
        WHERE w.attempt=%s AND w.revision=%s AND a.enrollment=%s""", (attempt, revision, eid))
    origin = {k: data.get(k) for k in ("source", "transcriptId")}
    if (not saved or saved["parts"].get(part) != data.get("text")
        or saved["provenance"].get("origins", {}).get(part) != origin):
        return False
    _, b = mastery.binding(db, actor, eid)
    refused = db.execute("""SELECT op.receipt->>'version' FROM learning_mastery_commands c
        JOIN learning_operations op ON op.id=c.id
        JOIN learning_mastery_events o ON o.binding=c.binding AND o.event_id='course-outcome:'||c.id
          AND o.type='command_outcome'
        WHERE c.binding=%s AND c.kind='turn' AND c.status='rejected'
          AND (op.app_id,op.tenant_id,op.subject_id)=(%s,%s,%s)
          AND op.receipt->>'state'='rejected'
          AND c.payload->>'purpose'='answer' AND c.payload->>'attemptId'=%s
          AND c.payload->>'workRevision'=%s AND c.payload->>'publicActionId'=%s
          AND c.payload->>'publicQuestionId'=%s AND o.data->>'reason'='not_started' LIMIT 1""",
        (b["id"], *actor.owner, attempt, str(revision), data.get("actionId"), data.get("questionId"))).fetchone()
    if not refused or not str(refused[0]).isdigit():
        return False
    previous_version = int(refused[0])
    return (type(scope.get("version")) is int and scope["version"] <= previous_version < version
            and fingerprint == digest(["lesson_work", eid, previous_version, data]))


def validate_work_draft(db, actor, eid, version, data, *, consume=False, retained=False, work_ref=None):
    """Check a dictated work entry without submitting or consuming it on save."""
    work.check(data.get("source") in {"voice_transcript", "edited_transcript"})
    _scope(db, actor, "mastery", eid, version, data)
    current = _one(db, """SELECT d.transcript,d.uncertain,g.scope FROM learning_mastery_voice_drafts d
        JOIN learning_mastery_voice_grants g USING(call_id)
        WHERE d.id=%s AND g.target_kind='mastery' AND g.target_id=%s""", (data.get("transcriptId"), eid))
    work.check(current)
    scope = current["scope"]
    same = (scope["generation"] == data["generation"] and
            (scope["version"] == version or retained and scope["version"] < version)
            and all(data.get(k) == scope[k] for k in ("purpose", "actionId", "questionId")))
    if not same and retained and consume:
        from . import mastery_transfer

        e, b = mastery.binding(db, actor, eid)
        attempt = work.active(db, e, e["state"].get("attempt"))
        same = mastery_transfer.retained_voice(db, actor, eid, b, attempt, scope)
    work.check(same)
    if data["source"] == "voice_transcript":
        work.check(not current["uncertain"] and data["text"] == current["transcript"])
    if consume:
        ident = data["transcriptId"]
        fp = digest(["lesson_work", eid, version, data])
        prior = db.execute("SELECT fingerprint FROM learning_mastery_voice_confirmations WHERE draft_id=%s",
                           (ident,)).fetchone()
        if prior:
            work.check(prior[0] == fp or retained and _retained_confirmation(
                db, actor, eid, version, data, scope, work_ref, prior[0]))
        else:
            db.execute("""INSERT INTO learning_mastery_voice_confirmations(draft_id,fingerprint,source)
                       VALUES(%s,%s,%s)""", (ident, fp, data["source"]))
