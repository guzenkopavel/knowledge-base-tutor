"""Reconcile explicit corrections after a window's last accepted extraction."""

import json
from collections import defaultdict
from hashlib import sha256

from services.memory.profile_extraction_windows import capture
from services.memory.profile_mutation_client import (
    MutationConflict,
    owner_pages,
    submit,
)
from services.memory.scope import ContactNotAuthorized
from services.memory.sessions import new_id

_RULE = """Decide if the later user messages explicitly withdraw the old assertion for the same field and replace it with the new assertion.
Only use the given chronological inputs. Additional skills, simultaneous goals, another speaker, roles, examples, uncertain or hypothetical statements are NOT corrections. Never assume latest wins.
Return JSON only {"superseded":true,"withdrawal":"exact quote","replacement":"exact quote"} when the user explicitly corrected an error, postponed the previous goal or switched from the previous format. Copy verbatim. Withdrawal must be the exact clause or phrase explicitly retracting the old assertion in the later messages. Replacement must be a distinct exact phrase from new_source stating the new value. Omit adjacent punctuation. Never copy a withdrawal from the original claim. Otherwise return {"superseded":false}."""


def supported(answer, later, replacement):
    withdrawal = answer.get("withdrawal")
    quote = answer.get("replacement")
    return (
        answer.get("superseded") is True
        and isinstance(withdrawal, str)
        and len(withdrawal.strip()) >= 6
        and any(withdrawal in s for s in later)
        and isinstance(quote, str)
        and len(quote.strip()) >= 4
        and quote in replacement
        and withdrawal.strip() != quote.strip()
    )


def _guard(db, snapshot, lease):
    row = db.execute(
        """SELECT config_revision FROM memory_profile_extraction_jobs WHERE window_id=%s AND lease_id=%s
       AND status='delivering' AND lease_until>clock_timestamp() FOR UPDATE""",
        (snapshot["window"], lease),
    ).fetchone()
    if (
        not row
        or row[0] != snapshot["config_revision"]
        or capture(db, snapshot["window"]) != snapshot
    ):
        raise ContactNotAuthorized()


def _evidence_hash(snapshot, peer):
    return sha256(
        json.dumps([snapshot, peer], sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _deliver_pending(db, snapshot, lease):
    window = snapshot["window"]
    for prior, revision, version, key, peer_id, evidence in db.execute(
        """SELECT prior_id,prior_revision,owner_version,owner_key,peer_window,evidence_hash
      FROM memory_window_supersessions WHERE window_id=%s AND NOT completed ORDER BY owner_version""",
        (window,),
    ).fetchall():
        with db.transaction():
            _guard(db, snapshot, lease)
            if (
                not peer_id
                or not evidence
                or _evidence_hash(snapshot, capture(db, peer_id)) != evidence
            ):
                raise ContactNotAuthorized()
        receipt = submit(
            *snapshot["scope"][:3],
            {
                "action": "reject",
                "expected_profile_version": version,
                "expected_revision": revision,
            },
            key,
            prior,
        )
        if (
            receipt["claim_id"],
            receipt["revision"],
            receipt["profile_version"],
            receipt["state"],
        ) != (prior, revision + 1, version + 1, "rejected"):
            raise MutationConflict()
        db.execute(
            "UPDATE memory_window_supersessions SET completed=true WHERE window_id=%s AND owner_key=%s",
            (window, key),
        )


def _pairs(db, snapshot, allowed):
    # Only machine-extracted claims, never a form or an owner-edited revision.
    app, tenant, user, persona = snapshot["scope"]
    current = snapshot["window"]
    rows = db.execute(
        """SELECT i.receipt->>'claim_id',i.field,i.source_id,i.window_id,
            memory_knowledge_time(r.commit_transaction),s.session_id,s.seq
        FROM memory_profile_extraction_items i JOIN memory_engine_windows w USING(window_id)
        JOIN memory_engine_window_runs wr USING(window_id)
        JOIN memory_event_sources s ON s.service_id=i.source_id AND s.current_rev=i.source_revision
        JOIN memory_sessions sess ON sess.session_id=s.session_id
        JOIN memory_event_revisions r ON (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)
          =(s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
        WHERE (w.app_id,w.tenant_id,w.user_id,w.persona_id)=(%s,%s,%s,%s)
          AND i.field=ANY(%s) AND i.receipt->>'revision'='1' AND wr.status='summarized'
          AND s.scene_key='' AND sess.audience='private' AND s.revoked_at IS NULL
          AND r.event->'data'->>'stage'='final_input' AND r.event->'meta'->>'role'='user'
          AND NOT EXISTS(SELECT 1 FROM memory_profile_extraction_item_bases b
            WHERE b.window_id=i.window_id AND b.ordinal=i.ordinal)
          ORDER BY 5,6,7""",
        (app, tenant, user, persona, allowed),
    ).fetchall()
    if not any(row[3] == current for row in rows) or len(rows) < 2:
        return
    active = defaultdict(dict)
    for version, items in owner_pages(app, tenant, user):
        for item in items:
            if (
                item["state"] == "disputed"
                and item["basis_type"] == "memory"
                and not item["qualifier"]
                and item["revision"] == 1
                and item["fact"]["field"] in allowed
            ):
                active[item["fact"]["field"]][item["claim_id"]] = item["fact"]["value"]
    for field, values in active.items():
        pair = [r for r in rows if r[1] == field and r[0] in values]
        if (
            len(values) != 2
            or len(pair) != 2
            or current not in (pair[0][3], pair[1][3])
        ):
            continue
        old, new = pair
        if old[4] is None or new[4] is None or old[4] >= new[4]:
            continue
        try:
            previous = capture(db, old[3] if new[3] == current else new[3])
        except ContactNotAuthorized:
            continue
        sources = {
            s["id"]: s["text"] for s in previous["sources"] + snapshot["sources"]
        }
        if any(
            r[2] not in sources
            or not isinstance(values[r[0]], str)
            or values[r[0]] not in sources[r[2]]
            for r in pair
        ):
            continue
        # A delayed older window may finish last. The evidence order is
        # determined by commit time, never the order of the workers.
        latest = snapshot if new[3] == current else previous
        lines = [s["id"] for s in latest["sources"]]
        start = lines.index(old[2]) + 1 if old[2] in lines else 0
        later = [sources[i] for i in lines[start : lines.index(new[2]) + 1]]
        if not later:
            continue
        yield (
            version,
            previous,
            old[0],
            new[0],
            {
                "field": field,
                "prior": values[old[0]],
                "new": values[new[0]],
                "later": later,
                "new_source": sources[new[2]],
            },
        )


def reconcile_window(db, snapshot, lease, engine):
    settings = db.execute(
        "SELECT config FROM applications WHERE app_id=%s", (snapshot["scope"][0],)
    ).fetchone()[0]
    fields = settings.get("profile_extraction", {}).get("supersede_fields")
    if (
        not isinstance(fields, list)
        or not fields
        or not all(isinstance(f, str) for f in fields)
    ):
        return
    window = snapshot["window"]
    if db.execute(
        "SELECT 1 FROM memory_window_review_receipts WHERE window_id=%s", (window,)
    ).fetchone():
        return
    _deliver_pending(db, snapshot, lease)
    for _ in range(len(fields)):
        if not _reconcile_one(db, snapshot, lease, engine, fields):
            break
    # Both a positive decision and an unresolved dispute are terminal. The
    # receipt is committed before releasing the lease to survive ACK loss.
    with db.transaction():
        _guard(db, snapshot, lease)
        db.execute(
            "INSERT INTO memory_window_review_receipts(window_id) VALUES(%s) ON CONFLICT DO NOTHING",
            (window,),
        )


def _reconcile_one(db, snapshot, lease, engine, fields):
    window = snapshot["window"]
    for version, previous, old, new, data in _pairs(db, snapshot, fields):
        result = engine.window_decision(snapshot["bank"], _RULE, data)
        if result.get("superseded") is True and not supported(
            result, data["later"], data["new_source"]
        ):
            # A quote invented by the model never reaches the owner. Allow
            # one repair before committing the unresolved decision.
            result = engine.window_decision(
                snapshot["bank"],
                _RULE + " Recheck verbatim substrings. Return false when uncertain.",
                data,
            )
        if not supported(result, data["later"], data["new_source"]):
            continue
        with db.transaction():
            _guard(db, snapshot, lease)
            if capture(db, previous["window"]) != previous:
                raise ContactNotAuthorized()
            db.execute(
                """INSERT INTO memory_window_supersessions
                (window_id,prior_id,newer_id,prior_revision,owner_version,owner_key,peer_window,evidence_hash)
                VALUES(%s,%s,%s,1,%s,%s,%s,%s) ON CONFLICT(window_id,prior_id) DO NOTHING""",
                (
                    window,
                    old,
                    new,
                    version,
                    new_id("supersede"),
                    previous["window"],
                    _evidence_hash(snapshot, previous),
                ),
            )
        _deliver_pending(db, snapshot, lease)
        # Re-read the owner version before any further change.
        return True
    return False
