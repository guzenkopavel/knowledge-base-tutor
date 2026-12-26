"""Read-only AT-03 provenance and window checks. No fact writes."""
import hashlib
import hmac
import base64
from contextlib import contextmanager, ExitStack
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
from episode_stage import stage_path
sys.path.insert(0, str((stage_path() / "scripts/course-pilot")
                      if os.environ.get("COURSE_EPISODE_ID") == "at03-episode2"
                      else ROOT / "scripts/course-pilot"))
from episode_at03 import SCOPES, evidence, EXPECTED, COMMITMENT_COUNTS
from latency_voice_evidence import journal, promise_reference, promise_ok
from latency_mentor_evidence import check_persona_packet, fetch_pinned_profile
from latency_voice_windows import current_windows
from latency_window_evidence import wait_window, memory_read_probe
from latency_dialogues import profile_values
from services.courses.companion_client import Companion


class WindowUnproven(Exception):
    """The requested window was not established within the evidence boundary."""


@contextmanager
def connections():
    import psycopg
    opts = dict(autocommit=True, connect_timeout=5,
                options="-c default_transaction_read_only=on -c statement_timeout=3000")
    with ExitStack() as stack:
        yield tuple(stack.enter_context(psycopg.connect(os.environ[k], **opts)) for k in
                    ("COURSES_DSN", "COURSE_DIALOGUE_MEMORY_DSN", "COURSE_DIALOGUE_PROFILE_DSN"))


def authorize(subject, guard=None):
    if guard is None:
        from episode_operator import browser_guard
        guard = browser_guard()
    if subject != guard["subject"]:
        raise ValueError("wrong_subject")
    return guard


def reference(db, data, message):
    row = db.execute("""SELECT remote_receipt,agent_id,scene_id,lesson_id,state
      FROM memory_dispatch WHERE app_id='a' AND tenant_id='demo'
      AND subject_id=%s AND eid=%s AND source_id=%s""",
      (data["subject"], data["enrollment"], message)).fetchone()
    if (not row or row[1] != data["teacher"] or row[2] != data["scene"]
            or row[3] != data["lesson"] or row[4] != "committed"
            or not isinstance(row[0], dict) or not isinstance(row[0].get("id"), str)
            or type(row[0].get("rev")) is not int or row[0]["rev"] < 1):
        raise ValueError("unconfirmed_source")
    return dict(source_id=row[0]["id"], source_rev=row[0]["rev"], persona=row[1],
                scene=row[2] or "", branch="main")


def receipt(data, guard=None):
    step = data["step"]
    if step not in SCOPES or data["teacher"] not in ("tutor", "mentor"):
        raise ValueError("invalid_step")
    authorize(data["subject"], guard)
    semantic = evidence(step, data["response"]) if step in EXPECTED or step == "language_check" else {"status": None, "reasons": []}
    result = dict(journal=False, provenance=False, commitments=False,
                  expectedCommitments=None, observedCommitments=None, commitmentState="unproven",
                  failure=None, semantic=semantic)
    try:
        from services.courses.storage import digest
        with connections() as (c, m, p):
            journal(c, subject=data["subject"], enrollment=data["enrollment"], message=data["message"],
                    teacher=data["teacher"], scene=data["scene"], lesson=data["lesson"])
            result["journal"] = True
            agent = reference(c, data, data["message"])
            user = reference(c, data, digest([data["message"], "user"]))
            if agent["source_id"] == user["source_id"]:
                raise ValueError("duplicate_source")
            row = m.execute("""SELECT r.event->'data'->>'text' FROM memory_event_sources s
              JOIN memory_event_revisions r ON
              (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
              (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
              WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id,s.current_rev)
                =('a','demo',%s,%s,%s,'main',%s,%s) AND s.revoked_at IS NULL
              AND r.event->'meta'->>'role'='agent' AND r.event->'data'->>'kind'='message'
              AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)""",
              (data["subject"], data["teacher"], data["scene"] or "", agent["source_id"], agent["source_rev"])).fetchone()
            if not row or row[0] != data["response"]:
                raise ValueError("response_source_mismatch")
            expected = COMMITMENT_COUNTS.get(step)
            ref = None
            if expected is not None and data.get("promiseMessage"):
                try:
                    ref = promise_reference(c, dict(data, promiseMessage=data["promiseMessage"]))
                except ValueError as exc:
                    if str(exc) != "personal promise receipt missing":
                        raise
            client = Companion("a", "demo", data["subject"], data["teacher"], data["scene"], data["lesson"])
            packet = client.context("Что мы обсуждали?", 4096)
            check_persona_packet(m, packet, app="a", tenant="demo", subject=data["subject"],
                persona=data["teacher"], scene=data["scene"] or "", branch="main",
                profile_db=p, profile_fetch=fetch_pinned_profile)
            result["provenance"] = True
            if step == "language_check":
                # The course context uses learning.language; the profile owner
                # dictionary uses human.language. Verify the former against
                # the exact original user event, without claiming a profile window.
                from episode_at03 import SCENARIO
                prompt = next(s["prompt"] for s in SCENARIO if s["id"] == "promise_cafe")
                ref = reference(c, dict(data, lesson=data["languageLesson"], scene=None),
                                digest([data["languageMessage"], "user"]))
                original = m.execute("""SELECT r.event->'data'->>'text' FROM memory_event_sources s
                  JOIN memory_event_revisions r ON
                  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                  (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.service_id,s.current_rev)
                  WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id,s.current_rev)
                  =('a','demo',%s,%s,'','main',%s,%s) AND s.revoked_at IS NULL
                  AND r.event->'meta'->>'role'='user' AND r.event->'data'->>'kind'='message'
                  AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)""",
                  (data["subject"], data["teacher"], ref["source_id"], ref["source_rev"])).fetchone()
                if not original or original[0] != prompt:
                    raise ValueError("language_source_mismatch")
                matches = [f for f in packet["facts"] if f.get("field") == "learning.language"
                           and f.get("value") == "русском"
                           and f.get("source") == {"id": ref["source_id"], "rev": ref["source_rev"]}]
                if len(matches) != 1:
                    result["semantic"] = {"status": "unproven", "reasons": ["preference_source_unproven"]}
            result["expectedCommitments"] = expected
            # Other independently valid promises are allowed. Only the exact
            # requested promise can establish this scenario's fulfilment.
            if expected is None:
                result["commitmentState"] = "not_required"
                result["commitments"] = True
            elif ref and promise_ok(data.get("promise")):
                found = [x for x in packet.get("commitments", []) if x.get("source") == ref]
                if len(found) > 1:
                    raise ValueError("duplicate_target_promise")
                if found and found[0].get("text", "").strip().casefold() == data["promise"].strip().casefold():
                    observed = found[0].get("fulfilled")
                    if type(observed) is int and 0 <= observed <= 3:
                        result["observedCommitments"] = observed
                    if ((found[0].get("promised"), observed) == (2, expected)
                            and len(found[0].get("evidence", [])) == expected):
                        result["commitmentState"] = "confirmed"
                        result["commitments"] = True
    except Exception as exc:
        # Preserve the stage already proven. A failed ownership check never
        # becomes a language uncertainty or permits further operations.
        if isinstance(exc, PermissionError):
            result["failure"] = "permission"
        elif result["journal"] and not result["provenance"]:
            result["failure"] = "provenance"
        elif result["provenance"]:
            result["failure"] = "commitment_integrity"
        else:
            result["failure"] = "journal_or_storage"

    return result


def window(data, guard=None):
    kind = data["kind"]
    expected = {"correction": (("correction", "альт"), ("addition", "гитар")),
                "withdrawal": (("withdrawal", "гитар"),)}.get(kind)
    if not expected or [s["kind"] for s in data["sources"]] != [k for k, _ in expected]:
        raise ValueError("invalid_window")
    previous = data.get("previousSources", [])
    if (kind == "correction" and (previous or data.get("previousProof"))
            or kind == "withdrawal" and [s["kind"] for s in previous] != ["correction", "addition"]):
        raise ValueError("invalid_window_history")
    authorize(data["subject"], guard)
    salt = os.environ.get("COURSE_PILOT_TRACE_SALT", "")
    if len(salt.encode()) < 32:
        raise ValueError("missing_salt")
    def sign(value):
        return hmac.new(salt.encode(), json.dumps(value, sort_keys=True, separators=(",", ":")).encode(),
                        hashlib.sha256).hexdigest()
    def boundary(kind, sources, windows):
        return dict(kind=kind, subject=sign(["subject", data["subject"]]),
                    sources=[sign(["source", src]) for src in sources],
                    windows=sorted(sign(["window", w]) for w in windows))
    def encode(payload):
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode() + "." + sign(["boundary", payload])
    def decode(token):
        if not isinstance(token, str) or len(token) > 4096:
            raise ValueError("invalid_boundary")
        body, sig = token.split(".")
        payload = json.loads(base64.urlsafe_b64decode(body))
        if not hmac.compare_digest(sig, sign(["boundary", payload])):
            raise ValueError("invalid_boundary")
        return payload
    with connections() as (c, m, p):
        def source(item):
            row = c.execute("""SELECT remote_receipt,agent_id,scene_id,lesson_id,state
              FROM memory_dispatch WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s
              AND eid=%s AND source_id=%s""",
              (data["subject"], data["enrollment"], _user_source(item["message"]))).fetchone()
            if (not row or row[1:] != ("tutor", None, item["lesson"], "committed")
                    or item.get("scene") is not None or not isinstance(row[0], dict)
                    or not isinstance(row[0].get("id"), str) or type(row[0].get("rev")) is not int
                    or row[0]["rev"] < 1):
                raise ValueError("window_source")
            return dict(source_id=row[0]["id"], source_rev=row[0]["rev"], persona="tutor", scene="", branch="main")
        prior = [source(s) for s in previous]
        current = [source(s) for s in data["sources"]]
        if len({s["source_id"] for s in prior + current}) != len(prior + current):
            raise ValueError("duplicate_source")
        probe = memory_read_probe(m)
        deadline = time.monotonic() + 120
        def confirm(sources, values):
            windows = set()
            for src, value in zip(sources, values):
                try:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise WindowUnproven
                    result = wait_window(probe, p, subject=data["subject"], value=value,
                                         timeout=remaining, **src)
                except TimeoutError:
                    raise WindowUnproven from None
                except ValueError as exc:
                    if str(exc) in ("Insufficient accepted sources for a window",
                                    "Completed window has no matching profile proof"):
                        raise WindowUnproven from None
                    raise
                if result != {"confirmedWindows": 1, "profileClaims": 1}:
                    raise ValueError("window_unconfirmed")
                windows.update(current_windows(probe, p, data["subject"], src, value))
            return windows
        prior_tags = set()
        if prior:
            if not data.get("previousProof"):
                raise WindowUnproven
            old = decode(data.get("previousProof"))
            expected_old = boundary("correction", prior, [])
            if (set(old) != set(expected_old) or any(old[k] != expected_old[k]
                    for k in ("kind", "subject", "sources"))
                    or not isinstance(old["windows"], list) or not old["windows"]
                    or not all(isinstance(w, str) and len(w) == 64 for w in old["windows"])):
                raise ValueError("prior_proof_changed")
            prior_tags = set(old["windows"])
        windows = confirm(current, [v for _, v in expected])
        payload = boundary(kind, current, windows)
        if prior_tags & set(payload["windows"]):
            raise ValueError("reused_window")
        active = [v for v, state in profile_values(p, data["subject"]) if state == "active"]
        forbidden = ("скрипк",) if kind == "correction" else ("скрипк", "альт")
        if any(old in v for old in forbidden for v in active):
            raise ValueError("stale_profile")
        required = ("альт", "гитар") if kind == "correction" else ("гитар",)
        if not all(any(v in fact for fact in active) for v in required):
            raise ValueError("missing_profile")
        return dict(status="confirmed", confirmedSources=len(current), proof=encode(payload))


def _user_source(message):
    from services.courses.storage import digest
    return digest([message, "user"])
