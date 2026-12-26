"""Optional bounded hint for a cold bank. This never authorizes a remote read."""
import os
from time import monotonic, sleep

import psycopg


def enabled():
    return (os.getenv("MEMORY_COURSE_COLD_BANK_WAIT") == "1"
            and os.getenv("MEMORY_ENGINE_WAKEUP") == "1")


def wait_for_bank(db, identity, sid, scope, scene_branch, bank, deadline):
    """Return whether a cold wait was attempted; caller must reauthorize afterwards.

    The connection must be idle. Every probe commits before sleeping. A polling
    or published status proves only an acknowledged submit, not consolidation.
    """
    if "event.write" not in identity.permissions or deadline - monotonic() <= .10:
        return False
    if db.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        return False
    end = min(monotonic() + .15, deadline - .10)
    try:
        with db.transaction():
            db.execute("SELECT set_config('statement_timeout','15ms',true)")
            existing = db.execute("""SELECT 1 FROM memory_engine_jobs
              WHERE bank_id=%s AND status IN ('polling','published') LIMIT 1""", (bank,)).fetchone()
            if existing:
                return False
            candidate = db.execute("""SELECT 1 FROM memory_event_sources s
              JOIN memory_event_revisions r ON
                (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
                (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
              LEFT JOIN memory_engine_jobs j ON j.source_id=s.service_id AND j.source_rev=s.current_rev
              WHERE s.session_id=%s AND (s.app_id,s.tenant_id,s.user_id,s.persona_id)=(%s,%s,%s,%s)
                AND s.principal=%s AND s.scene_key=%s AND s.branch=%s
                AND s.revoked_at IS NULL AND s.source_kind='event'
                AND r.event->'data'->>'kind'='message' AND r.event->'data'->>'stage'='final_input'
                AND NOT EXISTS (SELECT 1 FROM memory_source_redactions x WHERE x.source_id=s.service_id)
                AND (j.job_id IS NULL OR (j.bank_id=%s AND j.status IN ('ready','submitting')))
              LIMIT 1""", (sid, *scope, identity.principal, *scene_branch, bank)).fetchone()
        if not candidate:
            return False
        while monotonic() < end:
            with db.transaction():
                db.execute("SELECT set_config('statement_timeout','15ms',true)")
                ready = db.execute("""SELECT 1 FROM memory_engine_jobs
                  WHERE bank_id=%s AND status IN ('polling','published') LIMIT 1""", (bank,)).fetchone()
            if ready:
                break
            sleep(max(0, min(.020, end - monotonic())))
    except psycopg.Error:
        # Failure to observe readiness is never evidence of an empty bank.
        # The caller still performs its ordinary authorization and single recall.
        return True
    return True
