"""Incremental lookup of candidate IDs. This index never authorizes a read."""

from services.memory.engine_queue import _opaque

# The key is a contact, not a caller-provided search parameter. Sources are
# materialized on first use, then only the delta beyond the subject cursor.
_DELTA = """
SELECT s.service_id,s.current_rev,v.version,r.event
  FROM memory_source_versions v JOIN memory_event_sources s
    ON s.service_id=v.source_id AND s.current_rev=v.source_rev
  JOIN memory_sessions m ON m.session_id=s.session_id
  JOIN memory_event_revisions r ON
     (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
     (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
 WHERE v.version>%s AND v.version<=%s
   AND (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,m.channel,m.audience)=(%s,%s,%s,%s,%s,%s,%s,%s,'private')
   AND s.source_kind='event' AND s.revoked_at IS NULL
   AND r.event->'meta'->>'origin'='conversation' AND r.event->'data'->>'kind'='message'
 ORDER BY v.version LIMIT 128
"""

_LIMITS = {
    "recent": 65,
    "promise": 32,
    "unit": 96,
    "music.instrument": 32,
    "learning.language": 32,
    "learning.format": 32,
    "learning.goal": 32,
    "human.name": 32,
}


def select(db, contact, bank_parts, version, documents, classify):
    key = _opaque("scope-", list(contact))
    db.execute(
        "INSERT INTO memory_course_cursors(contact) VALUES(%s) ON CONFLICT DO NOTHING",
        (key,),
    )
    after = db.execute(
        "SELECT through_version FROM memory_course_cursors WHERE contact=%s FOR UPDATE",
        (key,),
    ).fetchone()[0]
    if after < version:
        while after < version:
            page = db.execute(_DELTA, (after, version, *contact)).fetchall()
            if not page:
                break
            # On revision the source may move to an entirely different
            # category. Do not leave its former category or document alias.
            revised = [source for source, rev, _, _ in page if rev > 1]
            if revised:
                db.execute(
                    "DELETE FROM memory_course_candidates WHERE contact=%s AND source_id=ANY(%s::text[])",
                    (key, revised),
                )
            entries = []
            for source, rev, seq, event in page:
                doc = _opaque("doc-", bank_parts + [source, rev])
                buckets = {"recent"}
                if not contact[5]:
                    buckets.update(classify(event))
                entries.extend((key, b, source, rev, seq, doc) for b in buckets)
            with db.cursor() as cursor:
                cursor.executemany(
                    """INSERT INTO memory_course_candidates VALUES (%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (contact,source_id,bucket) DO UPDATE SET
                       revision=excluded.revision,version=excluded.version,document=excluded.document""",
                    entries,
                )
            after = page[-1][2]
            if len(page) < 128:
                break
        db.execute(
            "UPDATE memory_course_cursors SET through_version=%s WHERE contact=%s",
            (version, key),
        )

    # Each category is capped independently. Plain conversation never pushes
    # the last correction or an outstanding promise out of the candidate set.
    ids = {
        row[0]
        for row in db.execute(
            """SELECT c.source_id FROM unnest(%s::text[],%s::integer[]) AS b(name,n)
           CROSS JOIN LATERAL (
               SELECT source_id FROM memory_course_candidates
               WHERE contact=%s AND bucket=b.name ORDER BY version DESC LIMIT b.n
           ) c
           UNION SELECT source_id FROM memory_course_candidates
                 WHERE contact=%s AND document=ANY(%s::text[])""",
            (list(_LIMITS), list(_LIMITS.values()), key, key, sorted(documents)[:64]),
        )
    }
    deliveries = db.execute(
        # A source may have many partial playback receipts. Retain the
        # longest confirmed prefix of the current revision, including after
        # a selective revocation. The full read rechecks speaker and scope.
        """SELECT DISTINCT ON (d.basis_id) d.derived_id
           FROM memory_source_dependencies d
           JOIN memory_event_sources m ON m.service_id=d.basis_id AND m.current_rev=d.basis_rev
           JOIN memory_event_sources s ON s.service_id=d.derived_id AND s.session_id=m.session_id AND s.turn_id=m.turn_id
           JOIN memory_event_revisions r ON
            (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
            (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
           WHERE d.basis_id=ANY(%s::text[]) AND s.revoked_at IS NULL
             AND r.event->'data'->>'kind'='delivery'
             AND r.event->'data'->>'confirmed' IN ('shown','played')
             AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
           ORDER BY d.basis_id,(r.event->'data'->>'prefix_chars')::integer DESC,s.seq DESC""",
        (list(ids),),
    ).fetchall()
    return list(ids.union(row[0] for row in deliveries))
