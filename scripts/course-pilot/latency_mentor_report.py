"""Reproduce the stopped dialogue3 diagnostic from offline PG clones and ledger."""
import argparse
from collections import Counter
import json
import os

from latency_dialogue_report import LL, ROOT, billing_snapshot, clone, read
from latency_mentor_evidence import check_persona_packet

TARGET = ROOT / "KnowledgeBase/SDD/changes/persea-courses-low-latency-dialogue/inputs/dialogue3-diagnostics.json"


def snapshot(base, subject):
    # Historical manifests are immutable. Reproject only the sources that
    # belonged to each packet; profile values were never persisted in Memory.
    from services.memory.course_context import _SQL, project
    with clone(base, "native-D") as connect:
        with connect("companion_memory") as db:
            rows = db.execute("""SELECT p.packet_id,p.principal,s.scene_key,s.branch,s.channel,
                p.profile_version FROM memory_context_packets p JOIN memory_sessions s USING(session_id)
                WHERE p.user_id=%s AND p.persona_id='mentor' AND p.course_evidence
                ORDER BY p.as_of,p.packet_id""", (subject,)).fetchall()
            packets = []
            for pid, principal, scene, branch, channel, version in rows:
                ids = [r[0] for r in db.execute(
                    "SELECT source_id FROM memory_context_packet_sources WHERE packet_id=%s", (pid,))]
                events = db.execute(_SQL.replace(" FOR SHARE OF s,g", ""),
                    ("a", "demo", subject, "mentor", principal, scene, branch, channel, ids)).fetchall()
                if len(events) != len(ids):
                    raise ValueError("Historical packet manifest no longer resolves")
                packet = project(events, scene, set(), [], None, 4096, "")
                proof = check_persona_packet(db, packet, subject=subject, persona="mentor",
                    scene=scene, branch=branch, forbidden=("Maple 57", "Cedar 83"))
                packets.append({"sourceCount": len(ids), "commitments": proof["commitments"],
                    "promised": [p["promised"] for p in packet["commitments"]],
                    "evidenceCount": proof["evidence"], "verifiedReferences": proof["verifiedReferences"],
                    "foreignMarker": False, "profileVersionPresent": version is not None})
            events = db.execute("""SELECT s.persona_id,s.scene_key='',r.event->'meta'->>'role',
                r.event->'data'->>'kind',count(*),
                bool_or(lower(coalesce(r.event->'data'->>'text','')) LIKE '%%maple 57%%'
                  OR lower(coalesce(r.event->'data'->>'text','')) LIKE '%%cedar 83%%')
                FROM memory_event_sources s JOIN memory_event_revisions r ON
                  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                  (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                WHERE s.user_id=%s GROUP BY 1,2,3,4 ORDER BY 1,2,3,4""", (subject,)).fetchall()
            scopes = [{"persona": persona, "scope": "personal" if personal else "role",
                       "role": role, "kind": kind, "count": count, "foreignMarker": marker}
                      for persona, personal, role, kind, count, marker in events]
            jobs = dict(db.execute("""SELECT status,count(*) FROM memory_engine_jobs WHERE user_id=%s
                GROUP BY status ORDER BY status""", (subject,)).fetchall())
            windows = dict(db.execute("""SELECT r.status,count(*) FROM memory_engine_windows w
                JOIN memory_engine_window_runs r USING(window_id) WHERE w.user_id=%s
                GROUP BY r.status ORDER BY r.status""", (subject,)).fetchall())
            extraction = dict(db.execute("""SELECT x.status,count(*) FROM memory_profile_extraction_jobs x
                JOIN memory_engine_windows w USING(window_id) WHERE w.user_id=%s
                GROUP BY x.status ORDER BY x.status""", (subject,)).fetchall())
            embeddings = dict(db.execute("""SELECT e.status,count(*) FROM memory_embedding_tasks e
                JOIN memory_engine_jobs j USING(job_id) WHERE j.user_id=%s
                GROUP BY e.status ORDER BY e.status""", (subject,)).fetchall())
        with connect("companion_courses") as db:
            dispatch = dict(db.execute("""SELECT state,count(*) FROM memory_dispatch WHERE subject_id=%s
                GROUP BY state ORDER BY state""", (subject,)).fetchall())
            messages = db.execute("""SELECT count(*),count(*) FILTER (WHERE shown_at IS NOT NULL),
                count(*) FILTER (WHERE packet_id IS NOT NULL) FROM lesson_messages WHERE subject_id=%s""",
                (subject,)).fetchone()
    return {"mentorPackets": packets, "eventScopes": scopes, "memoryJobs": jobs,
            "windows": windows, "profileExtraction": extraction, "embeddings": embeddings,
            "coursesDispatch": dispatch, "messages": messages[0], "shown": messages[1],
            "packetsPresent": messages[2]}


def export():
    base = LL / "dialogue3"
    plan = read(base / "plan.json")
    slot = plan["slots"][0]
    if slot["arm"] != "D" or not (base / (slot["slot"] + ".start")).is_file():
        raise ValueError("Unexpected campaign")
    result = read(base / (slot["slot"] + ".json"))
    opening = plan["baseline"]
    closing = result["accounting"]["last"]
    expected = {k: result["dispatches"].get(k, 0) for k in opening["counts"]}
    spent, routes = billing_snapshot(opening, closing, expected)
    return {"feature": "Persea Courses Low Latency Dialogue", "scope": "T012 diagnostic only",
        "arm": "D", "valid": False, "failurePhase": result["failurePhase"],
        "failureClass": result["errorType"], "exitCode": result["exitCode"],
        "steps": result["partialRecords"], "statusCounts": dict(Counter(r["status"] for r in result["partialRecords"])),
        "snapshot": snapshot(base, slot["subject"]),
        "billing": {"openingMicroUsd": opening["spent"], "closingReconciledMicroUsd": spent,
                    "deltaMicroUsd": spent - opening["spent"], "dispatches": routes,
                    "openingThrough": opening["through"], "closingThrough": closing},
        "limitations": ["No acceptance claim. D stopped at the mentor checkpoint.",
            "Mentor packets are reconstructed from their stored source manifests without profile values.",
            "A fresh own-persona promise is not evidence of cross-persona leakage.",
            "Post-run database states do not establish availability at response time.",
            "Later steps and correction windows were not executed."]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--export", action="store_true")
    args = parser.parse_args()
    data = export()
    if args.check:
        if data != read(TARGET):
            raise SystemExit("Sanitized diagnostic differs")
        print("Sanitized diagnostic matches")
    else:
        fd = os.open(TARGET, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
