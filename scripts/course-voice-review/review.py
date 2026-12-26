"""Read-only, sanitized review of a stopped voice-memory campaign clone.

No live service calls. Output contains aggregate counts and booleans only.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / "scripts/course-pilot"))
from latency_dialogue_report import clone
from latency_window_evidence import _manifests, _proofs, _owner_claim
from latency_dialogues import profile_values
from services.courses.storage import digest

LL = Path.home() / ".local/share/persea-tts-pilot/ll5"
STAGES = frozenset(("fact", "correction", "guitar", "padding_before", "correction_window",
                    "promise", "scene1", "grade_cafe_1", "partial", "repeat", "other",
                    "scene2", "mentor", "resume", "personal", "withdrawal", "fact_check"))
STATES = frozenset(("complete", "unproven", "contradicted", "confirmed", "failed"))


def probe_example(text):
    # Pass text via stdin only. Neither subprocess output nor errors can include
    # the input in the returned evidence.
    env = {"PATH": os.environ["PATH"], "HOME": str(Path.home()), "TSX_DISABLE_CACHE": "1"}
    p = subprocess.run(["node", "--import", "tsx", str(ROOT/"scripts/course-voice-review/probe.mjs")],
                       input=json.dumps(text), text=True, capture_output=True, cwd=ROOT,
                       env=env, timeout=30, check=False)
    if p.returncode:
        raise ValueError("example_probe_failed")
    result = json.loads(p.stdout)
    if set(result) != {"accepted", "sentenceMatched", "weatherTokenMatched", "wordCount", "broaderWeatherHint"}:
        raise ValueError("invalid_probe")
    return result


def recorded_metrics(base, arm):
    events = [json.loads(line) for line in (base/f"metrics-{arm}.jsonl").read_text().splitlines()]
    out = []
    for event in events:
        if event.get("event") != "finish":
            continue
        name, status = event.get("name"), event.get("status")
        if name not in STAGES or status not in STATES:
            raise ValueError("unrecognized_metric")
        out.append(dict(stage=name, status=status, journal=event.get("journal") is True,
                        provenance=event.get("provenance") is True,
                        semantic=event.get("semantic") if event.get("semantic") in
                        ("confirmed", "contradicted", "unproven") else None))
    return out


def recorded_progress(base, arm):
    events = [json.loads(line) for line in (base/f"progress-{arm}.jsonl").read_text().splitlines()]
    allowed = {"window": {"correction", "withdrawal"}, "stage": STAGES}
    result = []
    for event in events:
        kind, name = event.get("kind"), event.get("name")
        if kind not in allowed or name not in allowed[kind]:
            raise ValueError("unrecognized_progress")
        result.append({"kind": kind, "name": name})
    return result


def inspect(base, connect, arm):
    plan = json.loads((base/"plan.json").read_text())
    arms = [s for s in plan["slots"] if s["arm"] == arm]
    if len(arms) != 1:
        raise ValueError("ambiguous_arm")
    subject = arms[0]["subject"]
    scope = ("a", "demo", subject)
    with connect("companion_courses") as courses, connect("companion_memory") as memory, \
            connect("companion_user_profile") as profile:
        rows = courses.execute("""SELECT m.message_id,m.eid,l.lesson_id,m.shown_at IS NOT NULL
             FROM lesson_messages m JOIN lesson_sessions l USING(app_id,tenant_id,subject_id,eid)
             WHERE m.app_id='a' AND m.tenant_id='demo'
             AND m.subject_id=%s ORDER BY m.shown_at NULLS FIRST,m.expires_at,m.message_id""", (subject,)).fetchall()
        shown = [r for r in rows if r[3]]
        journal = Counter()
        teachers = Counter()
        evidence = {"correction": False, "guitar": False}
        seen_windows = set()
        seen_sources = set()
        for mid, eid, lesson, _ in shown:
            sources = (digest([mid, "user"]), mid)
            receipts = courses.execute("""SELECT source_id,state,agent_id,scene_id,lesson_id,remote_receipt
              FROM memory_dispatch WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s
              AND eid=%s AND source_id=ANY(%s)""", (subject, eid, list(sources))).fetchall()
            valid = (len(receipts) == 2 and {r[0] for r in receipts} == set(sources)
                     and all(r[1] == "committed" and r[4] == lesson and isinstance(r[5], dict)
                             and isinstance(r[5].get("id"), str) and type(r[5].get("rev")) is int
                             and r[5]["rev"] > 0 for r in receipts)
                     and len({(r[2], r[3]) for r in receipts}) == 1)
            journal["verified" if valid else "unproven"] += 1
            if not valid:
                continue
            user = next(r for r in receipts if r[0] == sources[0])
            teacher, scene, receipt = user[2], user[3], user[5]
            if teacher in ("tutor", "mentor") and (scene is None or isinstance(scene, str)):
                teachers[teacher + ("_personal" if scene is None else "_scene")] += 1
            else:
                teachers["unproven"] += 1
            if teacher != "tutor" or scene is not None:
                continue
            for window, state, extraction in _manifests(memory, scope, teacher, "", "main",
                                                          receipt["id"], receipt["rev"]):
                if state != "summarized" or extraction != "done":
                    continue
                proofs = _proofs(memory, window, scope, receipt["id"], receipt["rev"], "music.instrument")
                for label, value in (("correction", "альт"), ("guitar", "гитар")):
                    if any(_owner_claim(profile, scope, proof, claim, "music.instrument", value)
                           for proof, claim in proofs):
                        evidence[label] = True
                        seen_windows.add(window)
                        seen_sources.add(receipt["id"])
        all_windows = memory.execute("""SELECT count(DISTINCT w.window_id) FROM memory_engine_windows w
          JOIN memory_engine_window_runs r USING(window_id)
          JOIN memory_profile_extraction_jobs x USING(window_id)
          WHERE (w.app_id,w.tenant_id,w.user_id)=(%s,%s,%s)
          AND r.status='summarized' AND x.status='done'""", scope).fetchone()[0]
        active = {v for v, state in profile_values(profile, subject) if state == "active"}
        current = {"correction": any("альт" in v for v in active),
                   "guitar": any("гитар" in v for v in active),
                   "obsoleteActive": any("скрип" in v for v in active)}
        # The final shown response is proved by its committed delivery and the
        # current matching Memory source revision. No decryption is required.
        example = None
        if shown:
            mid, eid, lesson, _ = shown[-1]
            receipts = courses.execute("""SELECT remote_receipt,agent_id,scene_id FROM memory_dispatch
              WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s AND eid=%s
                AND source_id=%s AND lesson_id=%s AND state='committed'""",
              (subject, eid, mid, lesson)).fetchall()
            if (len(receipts) == 1 and isinstance(receipts[0][0], dict)
                    and receipts[0][1] in ("tutor", "mentor")):
                receipt, teacher, scene = receipts[0]
                events = memory.execute("""SELECT r.event->'data'->>'text'
                  FROM memory_event_sources s JOIN memory_event_revisions r ON
                    (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,
                     r.branch,r.source_id,r.source_rev)=
                    (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,
                     s.branch,s.source_id,s.current_rev)
                  WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id,s.current_rev)
                    =(%s,%s,%s,%s,%s,'main',%s,%s)
                    AND s.revoked_at IS NULL AND s.source_kind='event'
                    AND r.event->'meta'->>'role'='agent'
                    AND r.event->'data'->>'kind'='message'
                    AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)""",
                  (*scope, teacher, scene or "", receipt["id"], receipt["rev"])).fetchall()
                if len(events) == 1 and isinstance(events[0][0], str):
                    example = probe_example(events[0][0])
        return dict(shown=len(shown), journal=dict(journal), teacherScopes=dict(teachers), personalSourceProof=evidence,
                    proofWindows=len(seen_windows), proofSources=len(seen_sources),
                    summarizedDoneWindows=all_windows, activeProfile=current,
                    unshown=sum(not r[3] for r in rows), lastDeliveryExample=example)


def review(campaign):
    if not re.fullmatch(r"voice-memory[1-9][0-9]*-[AD]", campaign):
        raise ValueError("unsupported_campaign")
    base = LL / campaign
    if base.resolve(strict=True) != base or not base.is_dir():
        raise ValueError("unsafe_campaign")
    arm = campaign[-1]
    with clone(base, courses=f"native-{arm}") as connect:
        result = inspect(base, connect, arm)
    result["recorded"] = recorded_metrics(base, arm)
    result["progress"] = recorded_progress(base, arm)
    result["acceptance"] = "unproven"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--campaign", required=True)
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    try:
        result = review(args.campaign)
    except Exception as exc:
        # Never include exception text, connection details or payloads.
        print("Review failed: " + type(exc).__name__, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
