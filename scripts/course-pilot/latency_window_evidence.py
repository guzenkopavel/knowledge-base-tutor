"""Scoped, read-only pilot evidence. Returned values never contain identifiers or text."""
import time
import hashlib
from contextlib import contextmanager

import psycopg
from psycopg.pq import TransactionStatus

from services.memory.engine_windows import window_current
from services.memory.engine_queue import source_state


# Exact SQL fingerprints for the evidence queries below and the read-only
# source_state / published_authority_current / window_current checks. These
# are deliberately pinned, including the two FOR SHARE queries. A change to
# any query requires review and an integration test before updating its hash.
_MEMORY_READ_QUERIES = frozenset("""
fa96ba9df6e0f22d86e3dc3d6d53e822c81032182bbe4a69a76409bbaaab4690
49aa150988e216cd59117e123a84ed03361acbc40ab12cccd9ad1233892bed7a
91be74165ba9b1df57d32bb32b0102e3d8950982ed26f9902c2256a1a679607d
1f6f6e45d905781099e05eaeef55638609c59988f7ce5f03bb8afd26b7f6c1be
c6c3bcc0f7cb667295dafdd678d1b2005d371d88f0c6a84c823508fa400ee49d
c10c68b8fb421b9fb66051d3f68a34dc9c360b95402ad1be232ae672e8f5406c
b6147d6985ca29ae673ff9168ce4e9c3fe4d3ebe1492d8c2559da1a1e6619380
bf4e707a83694a1e7650f8d593b8a04ebf16556a9bb42078281c2275d6f5a7af
6d4c63080be6f4cecc7c3fef6a7a2bc9cec9d411e945e8587c7245c27c0bc019
16379300d8e66ca7c8b4c94546d6ecc438364b9bab57b1e450e1905107c36c23
d899a26c77be6e00ff081049aa37e0f286047922ba8118f105cda6c7beae3f20
400a161c7f8899f38b0737204f1710af1096b4220eb7d5ced6397cbccfe9b1a2
""".split())


class _ReadRows:
    """Expose fetch operations without handing callers a cursor or connection."""
    __slots__ = ("_cursor",)

    def __init__(self, cursor):
        self._cursor = cursor

    def fetchone(self):
        return self._cursor.fetchone()

    def fetchall(self):
        return self._cursor.fetchall()


class MemoryReadProbe:
    """Read evidence with the existing role, without committing any transaction.

    PostgreSQL requires a read-write transaction for the owner's FOR SHARE
    checks. The connection retains its read-only default. Only the pinned
    evidence SQL is exposed, and every transaction is rolled back on exit.
    """
    def __init__(self, connection):
        if not connection.autocommit or connection.info.transaction_status != TransactionStatus.IDLE:
            raise ValueError("An idle autocommit connection is required")
        if connection.execute("SHOW default_transaction_read_only").fetchone() != ("on",):
            raise ValueError("A read-only default is required")
        self._connection = connection
        self._active = False

    @contextmanager
    def transaction(self):
        if self._active or self._connection.info.transaction_status != TransactionStatus.IDLE:
            raise ValueError("An independent evidence transaction is required")
        with self._connection.transaction(force_rollback=True):
            self._connection.execute("SET TRANSACTION READ WRITE")
            self._active = True
            try:
                yield self
            finally:
                self._active = False

    def execute(self, query, params=None):
        if (not self._active or not isinstance(query, str)
                or hashlib.sha256(query.encode()).hexdigest() not in _MEMORY_READ_QUERIES):
            raise ValueError("Query is outside the memory evidence contract")
        return _ReadRows(self._connection.execute(query, params))


def memory_read_probe(connection):
    """Named control path for the voice evidence reader."""
    return connection if isinstance(connection, MemoryReadProbe) else MemoryReadProbe(connection)


def _remaining(deadline):
    return max(0.0, deadline - time.monotonic())


def _limits(db, deadline):
    # Bound each SQL statement and lock acquisition, including provenance checks.
    ms = max(1, min(250, int(_remaining(deadline) * 1000)))
    db.execute("SELECT set_config('statement_timeout',%s,true),set_config('lock_timeout',%s,true)",
               (str(ms) + "ms", str(min(ms, 100)) + "ms"))



class _Bound:
    def __init__(self, db, deadline):
        self.db, self.deadline = db, deadline

    def execute(self, query, params=None):
        if _remaining(self.deadline) <= 0:
            raise TimeoutError("Evidence deadline reached")
        _limits(self.db, self.deadline)
        return self.db.execute(query, params)

def _pause(deadline):
    time.sleep(min(2, _remaining(deadline)))


def _scope(app, tenant, subject):
    if not all(isinstance(x, str) and x for x in (app, tenant, subject)):
        raise ValueError("Invalid evidence scope")
    return app, tenant, subject


def _settings(db, app):
    row = db.execute("SELECT config FROM applications WHERE app_id=%s", (app,)).fetchone()
    cfg = row[0] if row else {}
    c, p, evidence = (cfg.get(k) for k in ("consolidation", "profile_extraction", "profile_evidence"))
    if (not isinstance(c, dict) or c.get("enabled") is not True
            or not isinstance(p, dict) or p.get("enabled") is not True
            or not isinstance(evidence, dict) or evidence.get("enabled") is not True
            or cfg.get("profile_integration") is not True):
        raise ValueError("Window processing is not enabled")
    threshold, size = c.get("threshold", 2), c.get("window_size", 32)
    if type(threshold) is not int or type(size) is not int or not 1 <= threshold <= size <= 32:
        raise ValueError("Invalid window threshold")
    return threshold


def _source(db, scope, persona, scene, branch, source_id, source_rev):
    row = db.execute("""SELECT s.current_rev,s.revoked_at,s.source_kind,
        j.job_id,j.bank_id,j.status FROM memory_event_sources s
      LEFT JOIN memory_engine_jobs j ON j.source_id=s.service_id AND j.source_rev=%s
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id)
        =(%s,%s,%s,%s,%s,%s,%s)""", (source_rev, *scope, persona, scene, branch, source_id)).fetchone()
    if not row or row[0] != source_rev or row[1] is not None:
        raise ValueError("Source is absent, changed or outside the requested scope")
    if row[5] in ("skipped", "cleaned", "cleanup", "retiring"):
        raise ValueError("Source retain is no longer current")
    return row


def _manifests(db, scope, persona, scene, branch, source_id, source_rev):
    # A recovered manifest can coexist with a retired predecessor.
    return db.execute("""SELECT w.window_id,r.status,x.status
      FROM memory_engine_windows w JOIN memory_engine_window_runs r USING(window_id)
      LEFT JOIN memory_profile_extraction_jobs x USING(window_id)
      JOIN memory_engine_window_members m USING(window_id)
      JOIN memory_engine_jobs j USING(job_id)
      JOIN memory_event_sources s ON s.service_id=j.source_id
      WHERE (w.app_id,w.tenant_id,w.user_id,w.persona_id)=(%s,%s,%s,%s)
        AND (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch,s.service_id)
           =(%s,%s,%s,%s,%s,%s,%s)
        AND j.source_rev=%s AND m.source_rev=j.source_rev AND s.current_rev=j.source_rev
        AND w.bank_id=j.bank_id AND r.status NOT IN ('cleanup','cleaned','skipped','retiring')
      ORDER BY w.created_at DESC""",
      (*scope, persona, *scope, persona, scene, branch, source_id, source_rev)).fetchall()


def _proofs(db, window, scope, source_id, source_rev, field):
    # Both the primary source and additional independent bases can support an item.
    return db.execute("""WITH bases AS (
        SELECT window_id,ordinal,source_id,source_revision,proof_id
          FROM memory_profile_extraction_items WHERE window_id=%s
        UNION ALL
        SELECT window_id,ordinal,source_id,source_revision,proof_id
          FROM memory_profile_extraction_item_bases WHERE window_id=%s)
      SELECT b.proof_id,i.receipt FROM bases b
      JOIN memory_profile_extraction_items i USING(window_id,ordinal)
      JOIN memory_profile_proofs p ON p.proof_id=b.proof_id
        AND (p.app_id,p.tenant_id,p.user_id,p.source_id,p.source_revision)=(%s,%s,%s,b.source_id,b.source_revision)
      WHERE b.source_id=%s AND b.source_revision=%s AND i.field=%s
        AND i.receipt IS NOT NULL AND NOT i.fenced""",
      (window, window, *scope, source_id, source_rev, field)).fetchall()


def _owner_claim(profile, scope, proof, receipt, field, value):
    if (not isinstance(receipt, dict) or receipt.get("state") != "active"
            or not isinstance(receipt.get("claim_id"), str)):
        return False
    revision, version = receipt.get("revision"), receipt.get("profile_version")
    if type(revision) is not int or type(version) is not int or revision < 1 or version < 1:
        return False
    row = profile.execute("""SELECT r.state,r.fact FROM user_profile_claims c
      JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
      JOIN user_profile_state s ON (s.app_id,s.tenant_id,s.user_id)=(c.app_id,c.tenant_id,c.user_id)
      WHERE (c.app_id,c.tenant_id,c.user_id,c.claim_id)=(%s,%s,%s,%s)
        AND c.current_revision>=%s AND r.profile_version>=%s AND s.profile_version>=%s
        AND r.basis->>'type'='memory' AND r.basis->'proofs' ? %s""",
      (*scope, receipt["claim_id"], revision, version, version, proof)).fetchone()
    if not row or row[0] != "active" or not isinstance(row[1], dict) or row[1].get("field") != field:
        return False
    text = row[1].get("value")
    if not isinstance(text, str):
        return False
    import re
    return (value.casefold() in text.casefold()
            and not re.search(r"не игра|больше не|раньше|прежде", text.casefold()))


def _possible_count(db, scope, persona, scene, branch):
    # An upper bound, including accepted sources not yet registered by the worker.
    return db.execute("""SELECT count(*) FROM memory_event_sources s
      JOIN memory_event_revisions r ON
        (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
        (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,s.current_rev)
      LEFT JOIN memory_engine_jobs j ON j.source_id=s.service_id AND j.source_rev=s.current_rev
      WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.scene_key,s.branch)=(%s,%s,%s,%s,%s,%s)
        AND s.revoked_at IS NULL AND
        (j.job_id IS NULL AND (r.event->'data'->>'stage'='final_input' OR s.source_kind='inline')
          OR j.status IN ('ready','submitting','polling','published'))""",
      (*scope, persona, scene, branch)).fetchone()[0]


def wait_window(memory_db, profile_db, *, app="a", tenant="demo", subject, persona, scene,
                branch="main", source_id, source_rev, field="music.instrument", value, timeout=900):
    scope = _scope(app, tenant, subject)
    if (not all(isinstance(x, str) for x in (persona, scene, branch, source_id, field, value))
            or not persona or not branch or not source_id or not field or not value
            or type(source_rev) is not int or source_rev < 1 or timeout <= 0):
        raise ValueError("Invalid window evidence request")
    deadline = time.monotonic() + timeout
    memory, profile = _Bound(memory_db, deadline), _Bound(profile_db, deadline)
    while _remaining(deadline) > 0:
        try:
            with memory_db.transaction():
                threshold = _settings(memory, app)
                source = _source(memory, scope, persona, scene, branch, source_id, source_rev)
                if source[3] is not None and source_state(memory, source[3])[0] != "eligible":
                    raise ValueError("Source authorization is no longer current")
                manifests = _manifests(memory, scope, persona, scene, branch, source_id, source_rev)
                candidates = []
                for window, status, extraction in manifests:
                    if status == "summarized" and extraction == "done" and window_current(memory, window):
                        candidates.extend((window, proof, receipt) for proof, receipt in
                            _proofs(memory, window, scope, source_id, source_rev, field))
                if manifests and all(status == "summarized" and extraction in ("done", "retired", "conflict")
                                     for _, status, extraction in manifests) and not candidates:
                    raise ValueError("Completed window has no matching profile proof")
                if not manifests and _possible_count(memory, scope, persona, scene, branch) < threshold:
                    raise ValueError("Insufficient accepted sources for a window")
            for window, proof, receipt in candidates:
                with profile_db.transaction():
                    matches = _owner_claim(profile, scope, proof, receipt, field, value)
                if not matches:
                    continue
                # Recheck Memory after the independent owner snapshot.
                with memory_db.transaction():
                    _source(memory, scope, persona, scene, branch, source_id, source_rev)
                    current = _manifests(memory, scope, persona, scene, branch, source_id, source_rev)
                    if ((window, "summarized", "done") in current and window_current(memory, window)
                            and (proof, receipt) in _proofs(memory, window, scope, source_id, source_rev, field)):
                        return {"confirmedWindows": 1, "profileClaims": 1}
            if candidates:
                raise ValueError("Current owner claim does not confirm the source proof")
        except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
            pass  # Retry only within the remaining deadline, outside all transactions.
        _pause(deadline)
    raise TimeoutError("Window evidence not confirmed")


def _wait_background(dsn, subject, timeout, app, tenant, require_window):
    scope = _scope(app, tenant, subject)
    if timeout <= 0:
        raise ValueError("Invalid background timeout")
    deadline = time.monotonic() + timeout
    stable = 0
    with psycopg.connect(dsn, autocommit=True, connect_timeout=3,
                         options="-c default_transaction_read_only=on") as db:
        bounded = _Bound(db, deadline)
        while _remaining(deadline) > 0:
            try:
                with db.transaction():
                    threshold = _settings(bounded, app)
                    row = bounded.execute("""WITH
                      o AS (SELECT outbox_id FROM memory_outbox WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)
                        AND kind IN ('source.created','source.revised')),
                      j AS (SELECT * FROM memory_engine_jobs WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)),
                      w AS (SELECT w.window_id,r.status AS rs,x.status AS xs FROM memory_engine_windows w
                        LEFT JOIN memory_engine_window_runs r USING(window_id)
                        LEFT JOIN memory_profile_extraction_jobs x USING(window_id)
                        WHERE (w.app_id,w.tenant_id,w.user_id)=(%s,%s,%s)),
                      unassigned AS (SELECT j.bank_id,count(*) AS n FROM j WHERE j.status='published'
                        AND NOT EXISTS (SELECT 1 FROM memory_engine_window_members m
                          JOIN memory_engine_window_runs r USING(window_id)
                          WHERE m.job_id=j.job_id AND r.status NOT IN ('cleaned','skipped'))
                        AND NOT EXISTS (SELECT 1 FROM memory_engine_window_members m
                          JOIN memory_engine_window_recovery q USING(window_id)
                          WHERE m.job_id=j.job_id AND q.completed_at IS NULL) GROUP BY j.bank_id)
                      SELECT
                        (SELECT count(*) FROM o LEFT JOIN memory_engine_outbox_seen s USING(outbox_id)
                          WHERE s.outbox_id IS NULL),
                        (SELECT count(*) FROM j WHERE status NOT IN ('published','cleaned','skipped')),
                        (SELECT count(*) FROM j JOIN memory_embedding_tasks e USING(job_id) WHERE e.status='ready'),
                        (SELECT count(*) FROM j WHERE status='published'
                          AND EXISTS (SELECT 1 FROM applications a WHERE a.app_id=%s
                            AND a.config->'embeddings'->'enabled'='true'::jsonb)
                          AND NOT EXISTS (SELECT 1 FROM memory_embedding_tasks e
                            WHERE e.job_id=j.job_id AND e.status IN ('done','retired'))),
                        (SELECT count(*) FROM w WHERE rs IS NULL OR
                          (rs NOT IN ('summarized','cleaned','skipped')) OR
                          (rs='summarized' AND xs IS DISTINCT FROM 'done')),
                        (SELECT count(*) FROM w WHERE rs='summarized' AND xs='done'),
                        (SELECT count(*) FROM unassigned WHERE n>=%s),
                        (SELECT coalesce(sum(n),0) FROM unassigned),
                        (SELECT count(*) FROM j WHERE status IN ('cleaned','skipped')),
                        (SELECT count(*) FROM w JOIN memory_engine_window_recovery q USING(window_id)
                          WHERE q.completed_at IS NULL),
                        (SELECT count(*) FROM w JOIN memory_profile_recovery_pending q USING(window_id)),
                        (SELECT count(*) FROM memory_profile_source_notices
                          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND delivered_at IS NULL),
                        (SELECT count(*) FROM w WHERE rs NOT IN ('cleaned','skipped','cleanup','retiring')
                          AND xs IN ('conflict','retired'))
                      """, (*scope, *scope, *scope, app, threshold, *scope)).fetchone()
                pending = sum(row[i] for i in (0, 1, 2, 3, 4, 6, 9, 10, 11))
                # Conflicts require intervention, even if an old window was retired.
                if row[12]:
                    raise ValueError("Profile processing has a terminal conflict")
                stable = stable + 1 if pending == 0 and (not require_window or row[5] > 0) else 0
                if stable >= 3:
                    return {"confirmedWindows": int(row[5]), "unassignedBelowThreshold": int(row[7]),
                            "retiredJobs": int(row[8])}
            except (psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable):
                stable = 0
            _pause(deadline)
    raise TimeoutError("Scoped background work not confirmed")


def wait_background(dsn, subject, timeout=900, *, app="a", tenant="demo"):
    """Successful evidence requires at least one confirmed window."""
    return _wait_background(dsn, subject, timeout, app, tenant, True)


def wait_quiescent(dsn, subject, timeout=900, *, app="a", tenant="demo"):
    """Failure cleanup only. Below-threshold work is never a confirmed window."""
    counts = _wait_background(dsn, subject, timeout, app, tenant, False)
    return {"quiescent": True, **counts}
