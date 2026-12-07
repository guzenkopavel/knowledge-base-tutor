"""Immutable provenance manifests for eventual isolated consolidation.

These manifests are not summaries and do not authorize returning engine text.
Readers must additionally check the requesting principal's complete scope.
"""
from services.memory.engine_queue import _opaque, source_state, published_authority_current


def capture_window(connection, scope, bank_id, limit=100, *, unassigned=False, minimum=1):
    """Capture up to limit published, currently eligible revisions atomically.

    Call within a transaction; source_state holds the relevant source and policy
    locks through commit. Text is not retained in the manifest.
    """
    if not 1 <= minimum <= limit <= 1000:
        raise ValueError('invalid window size')
    members, epoch, cursor = [], None, None
    # Apply the limit after eligibility checks: retired or paused older jobs
    # must not prevent later valid sources from entering a window.
    while len(members) < limit:
        after = '' if cursor is None else 'AND (created_at,job_id)>(%s,%s)'
        params = tuple(scope) + (bank_id, unassigned)
        if cursor is not None:
            params += cursor
        batch_size = max(32, limit)
        jobs = connection.execute(f'''SELECT job_id,source_rev,created_at FROM memory_engine_jobs
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s)
            AND bank_id=%s AND status='published'
            AND (NOT %s OR (NOT EXISTS (SELECT 1 FROM memory_engine_window_members m
              JOIN memory_engine_window_runs r ON r.window_id=m.window_id
              WHERE m.job_id=memory_engine_jobs.job_id AND r.status NOT IN ('cleaned','skipped'))
              AND NOT EXISTS (SELECT 1 FROM memory_engine_window_members m
                JOIN memory_engine_window_recovery q ON q.window_id=m.window_id
                WHERE m.job_id=memory_engine_jobs.job_id AND q.completed_at IS NULL)))
            {after} ORDER BY created_at,job_id LIMIT %s FOR SHARE''', params + (batch_size,)).fetchall()
        if not jobs:
            break
        for job, revision, created_at in jobs:
            cursor = (created_at, job)
            if not published_authority_current(connection, job):
                continue
            state, _, current_epoch = source_state(connection, job)
            if state != 'eligible':
                continue
            if epoch is not None and epoch != current_epoch:
                raise ValueError('inconsistent policy epoch')
            epoch = current_epoch
            members.append((job, revision))
            if len(members) == limit:
                break
        if len(jobs) < batch_size:
            break
    if len(members) < minimum:
        return None
    return store_window(connection, scope, bank_id, members, epoch)


def store_window(connection, scope, bank_id, members, epoch):
    """Store a manifest after the caller locked and authorized every member."""
    if not members or epoch is None:
        raise ValueError('empty or unversioned window')
    pinned = []
    for job, revision in members:
        if not published_authority_current(connection,job):
            raise ValueError('window member retain authorization changed')
        state, _, current_epoch, authority = source_state(connection, job, with_authority=True)
        if state != 'eligible' or current_epoch != epoch or authority is None:
            raise ValueError('window member authorization changed')
        operation=connection.execute('SELECT operation_id FROM memory_engine_jobs WHERE job_id=%s FOR SHARE',(job,)).fetchone()[0]
        pinned.append((job, revision, *authority, operation))
    manifest = sorted((str(job), revision, str(scope_generation), str(speaker_generation), str(operation))
                      for job, revision, scope_generation, speaker_generation, operation in pinned)
    window = _opaque('window-', [*scope,bank_id,epoch,manifest])
    inserted = connection.execute('''INSERT INTO memory_engine_windows
      (window_id,app_id,tenant_id,user_id,persona_id,bank_id,policy_epoch)
      VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING window_id''',
      (window,*scope,bank_id,epoch)).fetchone()
    if inserted:
        for job, revision, scope_generation, speaker_generation, operation in pinned:
            connection.execute('''INSERT INTO memory_engine_window_members
              (window_id,job_id,source_rev,scope_grant_generation,speaker_grant_generation,retain_operation_id)
              VALUES (%s,%s,%s,%s,%s,%s)''',
              (window,job,revision,scope_generation,speaker_generation,operation))
    return window


def window_current(connection, window_id):
    """Fail closed if any captured revision, writing policy or publication changed.

    This validates provenance only; it does not check a particular reader's
    permissions and must not by itself gate disclosure of a derived result.
    """
    window = connection.execute('SELECT policy_epoch FROM memory_engine_windows WHERE window_id=%s',
                                (window_id,)).fetchone()
    if not window:
        return False
    members = connection.execute('''SELECT m.job_id,m.source_rev,j.source_rev,j.status,
      m.scope_grant_generation,m.speaker_grant_generation,m.retain_operation_id,j.operation_id
      FROM memory_engine_window_members m JOIN memory_engine_jobs j ON j.job_id=m.job_id
      WHERE m.window_id=%s ORDER BY m.job_id FOR SHARE OF j''',(window_id,)).fetchall()
    if not members:
        return False
    for job, captured, current, status, scope_generation, speaker_generation, captured_operation, current_operation in members:
        if (captured != current or status != 'published' or captured_operation is None
                or captured_operation != current_operation or not published_authority_current(connection,job)):
            return False
        state, _, epoch, authority = source_state(connection,job,with_authority=True)
        if (state != 'eligible' or epoch != window[0] or scope_generation is None
                or speaker_generation is None or authority != (scope_generation, speaker_generation)):
            return False
    return True
