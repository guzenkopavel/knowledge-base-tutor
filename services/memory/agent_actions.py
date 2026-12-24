"""Window-level index of delivered agent statements. Never an assertion by the learner."""

import json

from services.memory.engine_windows import window_current
from services.memory.profile_extraction_windows import capture
from services.memory.recall import recall_sources
from services.memory.scope import ContactNotAuthorized

KINDS = ("commitment", "confirmation", "assignment", "information")

# Match exact message and delivery revisions, including the speaker and private scope.
# Reused before reflection, after reflection and at every context read.
_DELIVERED = """
JOIN memory_event_sources a ON a.session_id=u.session_id AND a.turn_id=u.turn_id
JOIN memory_sessions sess ON sess.session_id=a.session_id
JOIN memory_event_revisions r ON
 (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
 (a.app_id,a.tenant_id,a.user_id,a.persona_id,a.principal,a.scene_key,a.branch,a.source_id,a.current_rev)
JOIN memory_source_dependencies dep ON dep.basis_id=a.service_id AND dep.basis_rev=a.current_rev
JOIN memory_event_sources d ON d.service_id=dep.derived_id AND d.session_id=a.session_id
JOIN memory_event_revisions dr ON
 (dr.app_id,dr.tenant_id,dr.user_id,dr.persona_id,dr.principal,dr.scene_key,dr.branch,dr.source_id,dr.source_rev)=
 (d.app_id,d.tenant_id,d.user_id,d.persona_id,d.principal,d.scene_key,d.branch,d.source_id,d.current_rev)
JOIN memory_speaker_grants sg ON
 (sg.app_id,sg.tenant_id,sg.user_id,sg.persona_id,sg.principal,sg.channel,sg.audience,sg.scene_key,sg.branch,sg.role,sg.speaker)=
 (a.app_id,a.tenant_id,a.user_id,a.persona_id,a.principal,sess.channel,sess.audience,a.scene_key,a.branch,r.event->'meta'->>'role',r.event->'meta'->>'speaker')
WHERE sess.audience='private' AND u.revoked_at IS NULL AND a.revoked_at IS NULL AND d.revoked_at IS NULL
 AND a.principal=u.principal AND a.principal=d.principal
 AND r.event->'meta'->>'origin'='conversation' AND r.event->'meta'->>'role' IN ('agent','persona') AND r.event->'data'->>'stage'='generated'
 AND dr.event->'data'->>'kind'='delivery' AND dr.event->'data'->>'confirmed' IN ('shown','played')
 AND left(r.event->'meta'->>'event_id',9)<>'fragment.'
 AND (dr.event->'data'->>'prefix_chars')::int=length(r.event->'data'->>'text')
 AND NOT EXISTS (SELECT 1 FROM memory_source_redactions WHERE source_id IN (u.service_id,a.service_id,d.service_id))
"""
_MEMBERS = """
 FROM memory_engine_window_members m JOIN memory_engine_jobs j USING(job_id)
 JOIN memory_event_sources u ON u.service_id=j.source_id AND u.current_rev=j.source_rev
"""


def candidates(db, window):
    rows = db.execute(
        """SELECT a.service_id,a.current_rev,d.service_id,d.current_rev,r.event->'data'->>'text'"""
        + _MEMBERS
        + _DELIVERED
        + """ AND m.window_id=%s AND length(r.event->'data'->>'text') BETWEEN 1 AND 2000
      ORDER BY memory_knowledge_time(r.commit_transaction),a.seq,d.seq DESC LIMIT 32 FOR SHARE OF a,d,sg""",
        (window,),
    ).fetchall()
    return list({r[0]: r for r in rows}.values())


def select_actions(rows, result):
    chosen = {}
    for entry in result.get("actions", []):
        if not isinstance(entry, dict):
            continue
        i = entry.get("index")
        kind = entry.get("kind")
        if type(i) is int and 0 <= i < len(rows) and kind in KINDS:
            chosen[i] = (*rows[i][:4], kind)
    return list(chosen.values())


def extract_actions(db, engine, snapshot):
    with db.transaction():
        cfg = db.execute(
            "SELECT config FROM applications WHERE app_id=%s", (snapshot["scope"][0],)
        ).fetchone()[0]
        if cfg.get("agent_actions") is not True:
            return None
        if capture(db, snapshot["window"]) != snapshot:
            raise ContactNotAuthorized()
        rows = candidates(db, snapshot["window"])
    if not rows:
        return ([], [])
    result = engine.window_decision(
        snapshot["bank"],
        'Classify delivered assistant utterances only. Return JSON {"actions":[{"index":0,"kind":"commitment"}]}. '
        "Use zero-based input indices. Include promises (commitment), confirmations of orders, requests and changes (confirmation), "
        "assigned tasks (assignment), concrete service facts such as times, rooms or instructions (information). "
        "Omit greetings, questions, unaccepted offers and hypothetical examples. Never infer completion from a promise.",
        [{"index": i, "text": row[-1]} for i, row in enumerate(rows)],
    )
    return rows, select_actions(rows, result)


def store_actions(db, window, selection):
    if selection is None:
        return
    rows, items = selection
    if candidates(db, window) != rows:
        raise ContactNotAuthorized()
    for item in items:
        db.execute(
            """INSERT INTO memory_agent_actions(window_id,source_id,source_rev,delivery_id,delivery_rev,action_kind)
          VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
            (window, *item),
        )


def action_blocks(db, identity, session_id, session, body, version):
    if (
        identity.config.get("agent_actions") is not True
        or body["purpose"] != "direct_answer"
        or session[8] != "private"
        or body.get("anchor_packet_id")
    ):
        return []
    tenant, user, persona, _, _, scene, branch, channel = session[:8]
    rows = db.execute(
        """SELECT a.service_id,a.current_rev,k.action_kind,k.window_id
       FROM memory_agent_actions k JOIN memory_engine_window_runs wr ON wr.window_id=k.window_id
       JOIN memory_engine_window_members m ON m.window_id=k.window_id
       JOIN memory_engine_jobs j ON j.job_id=m.job_id
       JOIN memory_event_sources u ON u.service_id=j.source_id AND u.current_rev=j.source_rev"""
        + _DELIVERED
        + """ AND wr.status='summarized'
       AND (a.service_id,a.current_rev,d.service_id,d.current_rev)=(k.source_id,k.source_rev,k.delivery_id,k.delivery_rev)
       AND (a.app_id,a.tenant_id,a.user_id,a.persona_id,a.principal,a.scene_key,a.branch,sess.channel)=(%s,%s,%s,%s,%s,%s,%s,%s)
       AND a.session_id<>%s ORDER BY memory_knowledge_time(r.commit_transaction) DESC,a.seq DESC LIMIT 24
       FOR SHARE OF a,d,sg""",
        (
            identity.app_id,
            tenant,
            user,
            persona,
            identity.principal,
            scene,
            branch,
            channel,
            session_id,
        ),
    ).fetchall()
    if not rows:
        return []
    current = {w for w in {row[3] for row in rows} if window_current(db, w)}
    kinds = {(i, v): k for i, v, k, w in rows if w in current}
    if not kinds:
        return []
    refs = [{"id": i, "rev": v} for i, v in kinds]
    lookup = {
        "lookup": {"by_refs": refs},
        "min_version": version,
        "purpose": "direct_answer",
        "limit": len(refs),
    }
    hits = recall_sources(db, identity, session_id, lookup)["hits"]
    blocks = []
    for hit in hits:
        e = hit["evidence"]
        key = e["ref"]["id"], e["ref"]["rev"]
        payload = {"agent_statement": hit["text"], "kind": kinds[key], "at": e["at"]}
        blocks.append(
            {
                "kind": "episode",
                "area": hit["area"],
                "use": "on_request",
                "evidence": [e],
                "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            }
        )
    return blocks
