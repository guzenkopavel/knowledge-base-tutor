"""Read-only reconstruction on disposable Unix-socket clones of the stopped A arm."""
import json
from pathlib import Path
import sys

from episode_report import digest, directory, read, require, source_tree, valid_sha


def projection_summary(rows, project, check, db, subject, size):
    packet = project(rows, "", set(), [], None, 4041, "Что мы обсуждали?")
    try:
        check(db, packet, app="a", tenant="demo", subject=subject, persona="tutor", scene="", branch="main")
        provenance = "confirmed"
    except Exception:
        provenance = "unproven"
    promises = packet["commitments"]
    # Values, source IDs, message text and exception strings never leave this function.
    instruments = {"violin": "скрипк", "viola": "альт", "guitar": "гитар"}
    facts = {name: sum(stem in str(f.get("value", "")).casefold() for f in packet["facts"])
             for name, stem in instruments.items()}
    return dict(eventPrefix=size, availableEvents=len(rows), instrumentFactCounts=facts,
                provenance=provenance, factCount=len(packet["facts"]), historyCount=len(packet["history"]),
                commitments=[dict(promised=p["promised"], fulfilled=p["fulfilled"],
                                  evidenceCount=len(p["evidence"])) for p in promises],
                unexpectedForInitialStep=bool(promises))


def inspect(base, tree, tree_sha):
    require(valid_sha(tree_sha) and source_tree(tree) == tree_sha)
    expected = Path.home() / ".local/share/persea-tts-pilot/ll5/at03-episode1-A"
    require(base == expected)
    directory(base)
    for name in ("native-A", "native-pg"):
        data = base / name / "data"
        require(data.resolve(strict=True) == data and data.is_dir()
                and not (data / "postmaster.pid").exists() and not (data / "postmaster.pid").is_symlink())
    plan = json.loads(read(base / "plan.json"))
    payload = dict(plan)
    plan_sha = payload.pop("sha")
    require(digest(payload) == plan_sha and plan["campaign"] == "at03-episode1"
            and plan["source"]["episode"]["episodeTree"] == tree_sha)
    subjects = [r["subject"] for r in plan["slots"] if r["arm"] == "A"]
    require(len(subjects) == 1)
    subject = subjects[0]
    root = Path(__file__).resolve().parents[2]
    for p in (root / "scripts/course-pilot", root):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    from latency_dialogue_report import clone
    from latency_mentor_evidence import check_persona_packet
    from services.memory.course_context import project
    with clone(base, courses="native-A") as connect:
        with connect("companion_courses") as c:
            require(c.execute("SHOW transaction_read_only").fetchone()[0] == "on")
            message_count, shown = c.execute("""SELECT count(*),count(*) FILTER (WHERE shown_at IS NOT NULL)
              FROM lesson_messages WHERE app_id='a' AND tenant_id='demo' AND subject_id=%s""",
              (subject,)).fetchone()
            receipts = c.execute("""SELECT d.remote_receipt FROM lesson_messages l
              JOIN memory_dispatch d ON (d.app_id,d.tenant_id,d.subject_id,d.eid,d.source_id)=
                (l.app_id,l.tenant_id,l.subject_id,l.eid,l.message_id)
              WHERE l.app_id='a' AND l.tenant_id='demo' AND l.subject_id=%s AND l.shown_at IS NOT NULL
              AND d.agent_id='tutor' AND d.scene_id IS NULL AND d.state='committed'
              ORDER BY d.created_at,l.message_id""", (subject,)).fetchall()
            require(len(receipts) == message_count == shown == 3)
        with connect("companion_memory") as m:
            require(m.execute("SHOW transaction_read_only").fetchone()[0] == "on")
            scopes = m.execute("""SELECT DISTINCT s.principal,s.scene_key,s.branch,v.channel,v.audience
              FROM memory_event_sources s JOIN memory_sessions v ON v.session_id=s.session_id
              WHERE s.app_id='a' AND s.tenant_id='demo' AND s.user_id=%s
              AND s.persona_id='tutor' AND s.scene_key='' AND s.branch='main'""", (subject,)).fetchall()
            require(len(scopes) == 1 and scopes[0][1:] == ("", "main", "web", "private"))
            principal, scene, branch, channel, _ = scopes[0]
            pairs, rows, samples = set(), [], []
            for ordinal, (receipt,) in enumerate(receipts, 1):
                require(isinstance(receipt, dict) and isinstance(receipt.get("id"), str)
                        and type(receipt.get("rev")) is int)
                pair = m.execute("""SELECT session_id,turn_id FROM memory_event_sources
                  WHERE (app_id,tenant_id,user_id,persona_id,principal,scene_key,branch,service_id,current_rev)=
                    ('a','demo',%s,'tutor',%s,%s,%s,%s,%s)
                  AND source_kind='event' AND revoked_at IS NULL""",
                  (subject, principal, scene, branch, receipt["id"], receipt["rev"])).fetchall()
                require(len(pair) == 1 and pair[0] not in pairs)
                pairs.add(pair[0])
                turn = m.execute("""SELECT s.service_id,s.current_rev,r.event,s.session_id,s.turn_id
                  FROM memory_event_sources s JOIN memory_event_revisions r ON
                  (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                  (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
                  JOIN memory_sessions v ON v.session_id=s.session_id
                  JOIN memory_speaker_grants g ON
                  (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.principal,g.scene_key,g.branch,g.channel,g.audience,g.role,g.speaker)=
                  (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,v.channel,v.audience,
                   r.event->'meta'->>'role',r.event->'meta'->>'speaker')
                  WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.session_id,s.turn_id)=
                    ('a','demo',%s,'tutor',%s,%s,%s,%s,%s) AND s.source_kind='event' AND s.revoked_at IS NULL
                  AND v.channel='web' AND v.audience='private'
                  AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
                  AND NOT EXISTS (SELECT 1 FROM memory_record_basis b JOIN memory_records v USING(record_id)
                    WHERE b.source_id=s.service_id AND b.source_rev=s.current_rev AND v.revoked_at IS NULL
                    AND b.record_rev<v.current_rev AND NOT EXISTS (SELECT 1 FROM memory_record_basis n
                      WHERE n.record_id=b.record_id AND n.record_rev=v.current_rev AND n.source_id=b.source_id
                      AND n.source_rev=b.source_rev))
                  ORDER BY memory_knowledge_time(r.commit_transaction),s.seq""",
                  (subject, principal, scene, branch, *pair[0])).fetchall()
                require(len(turn) == 4 and any(r[0] == receipt["id"] and r[1] == receipt["rev"]
                        and r[2].get("meta", {}).get("role") == "agent"
                        and r[2].get("data", {}).get("kind") == "message" for r in turn))
                rows.extend(turn)
                samples.append(projection_summary(rows, project, check_persona_packet, m, subject, ordinal * 4))
    return dict(mode="stopped_clone_projection", arm="A", sourceTreeSha=tree_sha,
                messages=message_count, shown=shown, authorizedEvents=len(rows), prefixes=samples,
                limitation="Reconstructed prefixes, not recorded historical packets or exception causes. "
                "The original receipt suppresses exceptions; this cannot prove why it failed.")
