"""Authorised course.v1 context. Projection derives from live immutable evidence, not model text."""

import os
import re
from datetime import timedelta

from time import monotonic

from services.common.course_timing import span
from services.common.course_units import unit_id, unit_tag
from services.memory.course_candidates import select
from services.memory.engine_queue import _opaque
from services.memory.events import MemoryDisabled, StaleContext
from services.memory.course_read import Search, read_pair, seconds
from services.memory.course_cold_bank import enabled as cold_wait_enabled, wait_for_bank
from services.memory.packets import checked_anchor, course_grant_fingerprint, grant_fingerprint, store_packet
from services.memory.policies import lock_authorized_session
from services.memory.profile_extraction import (
    _REPORTED_SPEECH,
    _THIRD_PARTY,
    _UNSAFE_ASSERTION,
)
from services.memory.profile_projection_client import capture
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import new_id
from services.memory.working_state import token_count

# Same current source, contact and speaker must still be authorised. A confirmation
# is never inferred from a stored generated message or a completed model call.
_SQL = """
SELECT s.service_id,s.current_rev,r.event,s.session_id,s.turn_id
  FROM memory_event_sources s
  JOIN memory_sessions m ON m.session_id=s.session_id
  JOIN memory_event_revisions r ON
   (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
   (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
  JOIN memory_speaker_grants g ON
   (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.principal,g.scene_key,g.branch,g.channel,g.audience,g.role,g.speaker)=
   (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,m.channel,m.audience,r.event->'meta'->>'role',r.event->'meta'->>'speaker')
 WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,m.channel,m.audience)=(%s,%s,%s,%s,%s,%s,%s,%s,'private')
   AND s.service_id=ANY(%s::text[]) AND s.revoked_at IS NULL AND s.source_kind='event' AND r.event->'meta'->>'origin'='conversation'
   AND r.event->'data'->>'kind' IN ('message','delivery')
   AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
   AND NOT EXISTS (SELECT 1 FROM memory_record_basis b JOIN memory_records v USING(record_id)
      WHERE b.source_id=s.service_id AND b.source_rev=s.current_rev AND v.revoked_at IS NULL AND b.record_rev<v.current_rev
      AND NOT EXISTS (SELECT 1 FROM memory_record_basis n WHERE n.record_id=b.record_id AND n.record_rev=v.current_rev
      AND n.source_id=b.source_id AND n.source_rev=b.source_rev))
 ORDER BY memory_knowledge_time(r.commit_transaction),s.session_id,s.seq FOR SHARE OF s,g
"""
_NUM = {
    "one": 1,
    "two": 2,
    "three": 3,
    "один": 1,
    "два": 2,
    "три": 3,
    "1": 1,
    "2": 2,
    "3": 3,
}
_COUNT = (
    r"\b("
    + "|".join(_NUM)
    + r")\b(?:\s+(?:short|коротк\w+))?\s*(?:пример\w*|examples?)"
)
_CHANGE = re.compile(
    r"\b(?:вместо|оговорил\w+|ошиб(?:ся|лась)|поправ\w+|исправ\w+|а не|теперь|instead|correction|actually|rather than|misspoke|was mistaken)\b",
    re.IGNORECASE,
)
_INTEREST = re.compile(r"\b(?:ещ[её]|тоже|также|also|too)\b", re.IGNORECASE)
_PROMISE = re.compile(
    r"\b(?:дам|приведу|обещаю|покажу|подготовлю|пришлю|i(?: will|[’']ll) (?:give|show|send|prepare))\b",
    re.IGNORECASE,
)


def _facts(text):
    """Conservative surface spans. No free-form inference or implicit substitution."""
    t = text.lower()
    # Only exempt the rejected tail in an explicit "X, not Y" correction.
    # Do not treat a quotation, role, hypothetical or report as a personal fact.
    if _THIRD_PARTY.search(t) or _REPORTED_SPEECH.search(t):
        return
    if _CHANGE.search(t):
        t = re.sub(
            r",\s*(?:а не|not)\s+[-\w ]{1,80}(?=[.!]|$)", lambda m: " " * len(m[0]), t
        )
    if _UNSAFE_ASSERTION.search(t) or re.search(
        r"\b(?:представим|например|would|might)\b", t
    ):
        return
    for field, pattern in [
        (
            "music.instrument",
            r"\b(?:(?:я\s+)?играю\s+на\s+|i (?:also )?play (?:the )?)([\w-]+)",
        ),
        ("learning.language", r"\b(?:объясня\w* на|explain in)\s+([\w-]+)"),
        ("human.name", r"\b(?:меня зовут|my name is)\s+([\w-]+)"),
        ("learning.goal", r"\b(?:моя цель|my goal is)\s*[-—:]?\s+([^.,;!]{2,80})"),
    ]:
        for match in re.finditer(pattern, t):
            if not re.search(r"\b(?:не|not)\s*$", t[: match.start()]):
                yield field, text[match.start(1) : match.end(1)]
    if re.search(r"\b(?:давай|дай|приводи|хочу|give me|prefer)\b", t):
        match = re.search(_COUNT, t)
        if not match:
            match = re.search(r"\b(?:один|два|три|[123]) коротк\w+", t)
        if match:
            yield "learning.format", match.group()


_WITHDRAW = re.compile(
    r"\b(?:я\s+)?больше не играю на ([\w-]+)|\bi (?:no longer play|do not play|don't play) (?:the )?([\w-]+)\b",
    re.IGNORECASE,
)


def _statements(text):
    # Apply change markers only within the assertion they qualify. Check the
    # complete message first for attribution so splitting cannot detach a quote.
    if (
        _THIRD_PARTY.search(text)
        or _REPORTED_SPEECH.search(text)
        or re.search(
            r'[?«»“”"]|\b(?:если|возможно|например|допустим|представим|роль|герой|if|maybe|imagine|pretend|might)\b',
            text,
            re.IGNORECASE,
        )
    ):
        return
    correction = False
    for clause in re.split(
        r"[.!;\n]+|,\s+(?=(?:теперь|вместо|actually|instead)\b)",
        text,
        flags=re.IGNORECASE,
    ):
        clause = clause.strip()
        if not clause:
            continue
        if re.fullmatch(
            r"(?:я )?(?:оговорился|оговорилась|ошибся|ошиблась)|i (?:misspoke|was mistaken)|correction",
            clause,
            re.IGNORECASE,
        ):
            correction = True
            continue
        withdrawal = _WITHDRAW.fullmatch(clause)
        if withdrawal:
            correction = False
            yield (
                "music.instrument",
                next(x for x in withdrawal.groups() if x),
                "remove",
            )
            continue
        mode = (
            "add"
            if _INTEREST.search(clause)
            else "replace"
            if correction or _CHANGE.search(clause)
            else "assert"
        )
        correction = False
        for field, value in _facts(clause):
            # A named correction replaces that value only. Other instruments
            # were never retracted even if the new one is requested "instead".
            rejected = re.search(
                r",\s*(?:а не(?: на)?|not(?: the)?)\s+([\w-]+)\s*$",
                clause,
                re.IGNORECASE,
            )
            if field == "music.instrument" and rejected and mode == "replace":
                yield field, rejected[1], "remove"
                yield field, value, "add"
            else:
                yield field, value, mode


def project(rows, scene, documents, bank_parts, profile, budget, query):
    deliveries = {}
    for source, rev, event, sid, turn in rows:
        data = event["data"]
        if data["kind"] == "delivery" and data["confirmed"] in ("shown", "played"):
            ref = data["target"]
            key = (sid, turn, ref["id"], ref["rev"])
            if key not in deliveries or deliveries[key][0] < data["prefix_chars"]:
                deliveries[key] = (data["prefix_chars"], {"id": source, "rev": rev})
    facts, history, commitments, units = {}, [], [], set()
    promised_units = {}
    changed, seen, disputed = set(), set(), set()
    for source, rev, event, sid, turn in rows:
        data, meta = event["data"], event["meta"]
        if data["kind"] != "message":
            continue
        ref = {"id": source, "rev": rev}
        msg = {"role": meta["role"], "text": data["text"], "source": ref}
        text = data["text"]
        if meta["role"] == "agent":
            length, receipt = deliveries.get((sid, turn, source, rev), (0, None))
            if not length:
                continue
            msg.update(text=text[:length], delivery=receipt)
            if meta["event_id"].startswith("fragment.") or length < len(text):
                msg["partial"] = True
            elif not scene:
                key = meta["event_id"]
                if key.startswith("unit."):
                    unit = key.split(".")[1]
                    # Never move a delivered example to the nearest surviving
                    # promise after retraction, reordering or revision.
                    if unit in units or unit not in promised_units:
                        continue
                    current = promised_units[unit]
                    units.add(unit)
                    current["fulfilled"] += 1
                    current["evidence"].append({"source": ref, "delivery": receipt})
                elif _PROMISE.search(text) and not re.search(
                    r'\b(?:не|возможно|not|maybe|if)\b|[?«»“”"]', text, re.IGNORECASE
                ):
                    match = re.search(_COUNT, text.lower())
                    if match:
                        commitments.append(
                            {
                                "id": source,
                                "version": len(commitments) + 1,
                                "promised": _NUM[match[1]],
                                "fulfilled": 0,
                                "text": text,
                                "source": ref,
                                "delivery": receipt,
                                "evidence": [],
                            }
                        )
                        for ordinal in range(1, _NUM[match[1]] + 1):
                            promised_units[unit_tag(unit_id(source, rev, ordinal))] = (
                                commitments[-1]
                            )
                        continue
        elif meta["role"] == "user":
            if not scene:
                extracted = list(_statements(text))
                for field, value, mode in extracted:
                    seen.add(field)
                    before = facts.setdefault(field, {})
                    if mode == "remove":
                        before.pop(value.lower(), None)
                        if len(before) < 2:
                            disputed.discard(field)
                        changed.add(field)
                        continue
                    if mode == "replace":
                        changed.add(field)
                        before.clear()
                        disputed.discard(field)
                    elif before and value.lower() not in before and mode != "add":
                        disputed.add(field)
                    before[value.lower()] = {
                        "field": field,
                        "value": value,
                        "source": ref,
                    }
                if extracted or _CHANGE.search(text):
                    continue
        else:
            continue
        semantic = _opaque("doc-", bank_parts + [source, rev]) in documents
        history.append((semantic, len(history), msg))
    packet = {
        "facts": [],
        "history": [],
        "commitments": [],
        "disputed": sorted(disputed),
        "omitted": len(history) > 64,
    }

    def include(group, row):
        packet[group].append(row)
        if token_count(None, packet, []) > budget:
            packet[group].pop()
            packet["omitted"] = True

    for field in sorted(seen - disputed, key=lambda f: (f not in changed, f)):
        for item in facts[field].values():
            include("facts", item)
    for i, promise in enumerate(reversed(commitments)):
        include("commitments", promise | {"current": i == 0})
    if profile and not scene:
        for feature in profile.features:
            if (
                feature["field"] not in seen
                and feature["use"] != "may_ask"
                and not feature["qualifier"]
            ):
                include(
                    "facts",
                    {
                        "field": feature["field"],
                        "value": feature["value"],
                        "source": {
                            "id": feature["view_id"],
                            "rev": feature["revision"],
                            "profile": True,
                        },
                    },
                )
    for _, _, item in sorted(history, reverse=True)[:64]:
        include("history", item)
    packet["history"].reverse()
    return packet


def _check_own_delivery(db, identity, sid, scope, stamp, fingerprint, recheck, now):
    # The old packet cannot authorize a read. Require its original owner and
    # unexpired policy, plus exactly message, delivery and turn_end since then.
    checked_anchor(
        db,
        identity,
        sid,
        {
            "anchor_packet_id": recheck["packet_id"],
            "purpose": "direct_answer",
            "turn_id": "course",
        },
        scope,
        {**stamp, "version": stamp["version"] - 3},
        fingerprint,
        now,
    )
    rows = db.execute(
        """
      SELECT s.service_id,s.turn_id,r.event->'data'
        FROM memory_event_sources s
        JOIN memory_source_versions v ON v.source_id=s.service_id AND v.source_rev=s.current_rev
        JOIN memory_event_revisions r ON
         (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
         (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
        JOIN memory_sessions m ON m.session_id=s.session_id
        JOIN memory_speaker_grants g ON
         (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.principal,g.scene_key,g.branch,g.channel,g.audience,g.role,g.speaker)=
         (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,m.channel,m.audience,
          r.event->'meta'->>'role',r.event->'meta'->>'speaker')
       WHERE s.session_id=%s AND s.current_rev=1 AND s.revoked_at IS NULL
         AND v.version>%s AND v.version<=%s AND s.principal=%s
         AND r.event->'meta'->>'role'='agent' AND r.event->'meta'->>'origin'='conversation'
         AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
       ORDER BY v.version FOR SHARE OF s,g""",
        (sid, stamp["version"] - 3, stamp["version"], identity.principal),
    ).fetchall()
    if (
        len(rows) != 3
        or rows[0][0] != recheck["source_id"]
        or len({r[1] for r in rows}) != 1
        or [r[2]["kind"] for r in rows] != ["message", "delivery", "turn_end"]
    ):
        raise StaleContext()
    message, delivery = rows[0][2], rows[1][2]
    if (
        delivery["target"]["id"] != rows[0][0]
        or delivery["target"]["rev"] != 1
        or delivery["confirmed"] not in ("played", "shown")
        or delivery["prefix_chars"] != len(message["text"])
    ):
        raise StaleContext()


def _buckets(event):
    meta, text = event["meta"], event["data"]["text"]
    if meta["role"] == "user":
        yield from (field for field, _, _ in _statements(text))
    elif meta["role"] == "agent":
        if _PROMISE.search(text):
            yield "promise"
        if meta["event_id"].startswith("unit."):
            yield "unit"


def _verify_projection(db, contact, old, profile):
    # The previous selection is frozen. Never re-rank truncated history to
    # authorize audio. Only a complete course manifest qualifies for renewal.
    row = db.execute(
        """SELECT profile_version,profile_dictionary,profile_value_hash
             FROM memory_context_packets WHERE packet_id=%s AND course_evidence
             AND source_manifest_complete FOR SHARE""",
        (old,),
    ).fetchone()
    current = (
        (profile.version, profile.dictionary, profile.value_hash)
        if profile
        else (None, None, None)
    )
    if not row or tuple(row) != current:
        raise StaleContext()
    refs = [
        r[0]
        for r in db.execute(
            "SELECT source_id FROM memory_context_packet_sources WHERE packet_id=%s",
            (old,),
        )
    ]
    rows = db.execute(_SQL, (*contact, refs)).fetchall()
    if {r[0] for r in rows} != set(refs):
        raise StaleContext()
    return rows


def course_context(db, identity, sid, query, tokens, recheck=None):
    started = monotonic()
    body = {"purpose": "direct_answer", "turn_id": "course", "query": query}

    def read():
        lock_current_identity(db, identity)
        session = lock_authorized_session(db, identity, sid)
        scope = (identity.app_id, *session[:3])
        if (
            session[8] != "private"
            or session[7] != "web"
            or identity.config.get("agent_actions") is not True
        ):
            raise ContactNotAuthorized()
        enabled, epoch = db.execute(
            "SELECT read_enabled,policy_epoch FROM memory_pair_policies WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE",
            scope,
        ).fetchone()
        if not enabled:
            raise MemoryDisabled()
        return session, scope, epoch

    with span("authorize"), db.transaction():
        session, scope, epoch = read()
        bank_parts = list(scope) + list(session[5:7])
        initial = grant_fingerprint(db, identity, scope)
        initial_course = course_grant_fingerprint(db, identity, scope, sid, initial)
        enabled = (not recheck and os.environ.get("HINDSIGHT_API_URL")
                   and identity.config.get("semantic_search") is True)
        parallel = bool(enabled and not session[5] and os.getenv("MEMORY_COURSE_PARALLEL_READ") == "1")
        cold_wait = bool(enabled and cold_wait_enabled() and session and identity.permissions & {"event.write"}
                         and db.execute("SELECT write_enabled FROM memory_pair_policies WHERE "
                             "(app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)", scope).fetchone()[0])
        if parallel or cold_wait:
            original = db.execute(
                "SELECT version FROM memory_subject_versions WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE",
                scope[:3],
            ).fetchone()[0]
    search = None
    if enabled:
        timeout = seconds("COURSE_SEARCH_TIMEOUT", 0.42)
        budget = seconds("COURSES_CONTEXT_TIMEOUT", max(1.2, timeout + 0.2))
        search = Search(os.environ["HINDSIGHT_API_URL"], _opaque("bank-", bank_parts), query,
                        started + budget - 0.05 if parallel or cold_wait else float("inf"), timeout)
    if cold_wait and search is not None and not recheck:
        # Limit only a newly accepted source in this exact session. No open
        # transaction or row locks are retained during the bounded wait.
        with span("cold_bank_wait"):
            attempted = wait_for_bank(db, identity, sid, scope, session[5:7], search.bank, search.deadline)
        if attempted:
            with db.transaction():
                active, _, policy = read()
                fp = grant_fingerprint(db, identity, scope)
                course_fp = course_grant_fingerprint(db, identity, scope, sid, fp)
                version = db.execute("SELECT version FROM memory_subject_versions WHERE "
                    "(app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE", scope[:3]).fetchone()[0]
                if (active, policy, fp, course_fp, version) != (
                    session, epoch, initial, initial_course, original
                ):
                    raise StaleContext()
    deadline = search.deadline if parallel else None
    expected_stamp = (original, epoch, session[3]) if parallel else None

    def read_profile():
        if session[5]:
            return None
        if parallel:
            return capture(db, identity, sid, body, deadline=deadline, expected_stamp=expected_stamp)
        return capture(db, identity, sid, body)

    profile, documents, status = read_pair(search, read_profile, parallel)
    with span("recheck" if recheck else "assemble"), db.transaction():
        active, _, policy = read()
        fp = grant_fingerprint(db, identity, scope)
        course_fp = course_grant_fingerprint(db, identity, scope, sid, fp)
        if (session, epoch, initial, initial_course) != (active, policy, fp, course_fp):
            raise StaleContext()
        version = db.execute(
            "SELECT version FROM memory_subject_versions WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE",
            scope[:3],
        ).fetchone()[0]
        if parallel and version != (profile.stamp[0] if profile else original):
            # Capture checks its starting stamp and may advance the subject
            # version itself when it observes a new Profile version.
            raise StaleContext()
        stamp = {"version": version, "policy_epoch": epoch, "branch_rev": session[3]}
        if profile and (
            profile.scope != scope or profile.stamp != tuple(stamp.values())
        ):
            raise StaleContext()
        contact = scope + (identity.principal, *session[5:8])
        pid = new_id("pkt")
        now = db.execute("SELECT clock_timestamp()").fetchone()[0]
        if profile and profile.expires <= now:
            raise StaleContext()
        if recheck:
            _check_own_delivery(db, identity, sid, scope, stamp, fp, recheck, now)
        if recheck and recheck.get("proof_only"):
            rows = _verify_projection(db, contact, recheck["packet_id"], profile)
            packet = {
                "facts": [],
                "history": [],
                "commitments": [],
                "disputed": [],
                "omitted": True,
                "renewed_from": recheck["packet_id"],
            }
        else:
            with span("history"):
                ids = select(db, contact, bank_parts, version, documents, _buckets)
                rows = db.execute(_SQL, (*contact, ids)).fetchall()
            with span("facts_and_commitments"):
                packet = project(
                    rows, session[5], documents, bank_parts, profile, tokens - 55, query
                )
            if recheck and packet["omitted"]:
                raise StaleContext()
        expiry = now + timedelta(seconds=90)
        blocks = [
            {"area": "relation", "evidence": [{"ref": {"id": row[0]}} for row in rows]}
        ]
        # The source query locks every grant it used. A previously absent
        # grant may have been inserted after the earlier fingerprint query;
        # do not issue a packet whose evidence is absent from its authority.
        if course_grant_fingerprint(db, identity, scope, sid, fp) != course_fp:
            raise StaleContext()
        store_packet(
            db,
            identity,
            sid,
            body,
            scope,
            stamp,
            course_fp,
            pid,
            now,
            min(expiry, profile.expires) if profile else expiry,
            blocks,
            profile=profile,
        )
        db.execute(
            "UPDATE memory_context_packets SET course_evidence=true WHERE packet_id=%s",
            (pid,),
        )
        return packet | {"packet_id": pid, "coverage": {"semantic": status}}
