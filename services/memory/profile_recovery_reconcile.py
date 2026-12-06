"""Resolve uncertain profile extraction intents before rebuilding a window."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.memory.profile_mutation_client import fence_extraction


def run_once(connection):
    if not connection.autocommit:
        raise ValueError('profile recovery requires autocommit')
    with connection.transaction():
        row=connection.execute('''SELECT p.window_id,p.origin_window_id,w.app_id,w.tenant_id,w.user_id,a.config_revision
          FROM memory_profile_recovery_pending p JOIN memory_engine_windows w USING(window_id)
          JOIN applications a ON a.app_id=w.app_id
          WHERE p.status='pending' AND p.next_attempt<=clock_timestamp()
            AND (p.lease_until IS NULL OR p.lease_until<clock_timestamp())
          ORDER BY p.next_attempt,p.created_at FOR UPDATE OF p,a SKIP LOCKED LIMIT 1''').fetchone()
        if not row:
            return False
        window,origin,app,tenant,user,config_revision=row
        lease=uuid4()
        connection.execute('''UPDATE memory_profile_recovery_pending SET lease_id=%s,
          lease_until=clock_timestamp()+interval '90 seconds' WHERE window_id=%s''',(lease,window))
        # Serialize against scheduling on the origin before proving that no
        # extraction job exists. A scheduler now locks this same run row.
        origin_run=connection.execute('''SELECT r.status FROM memory_engine_window_runs r
          JOIN memory_engine_windows w USING(window_id)
          WHERE r.window_id=%s AND (w.app_id,w.tenant_id,w.user_id)=(%s,%s,%s)
            AND w.persona_id=(SELECT persona_id FROM memory_engine_windows WHERE window_id=%s)
          FOR UPDATE OF r SKIP LOCKED''',(origin,app,tenant,user,window)).fetchone()
        if not origin_run:
            _release(connection,window,lease,delay=30)
            return True
        job=connection.execute('''SELECT status,owner_version,dictionary_revision,config_revision
          FROM memory_profile_extraction_jobs WHERE window_id=%s FOR UPDATE''',(origin,)).fetchone()
        no_intents = not job or (job[0] in ('retired','done') and any(x is None for x in job[1:]) and not
            connection.execute('SELECT 1 FROM memory_profile_extraction_items WHERE window_id=%s LIMIT 1',
                               (origin,)).fetchone())
        if no_intents and window != origin and origin_run[0] in ('cleaned','skipped'):
            # A missing job or a terminal job with no intents cannot have sent
            # a write. A blocked or inherited origin must not be treated as
            # fresh: its ancestry remains authoritative.
            unresolved=connection.execute('''SELECT 1 FROM memory_profile_recovery_exclusions WHERE window_id=%s
              UNION ALL SELECT 1 FROM memory_profile_recovery_pending WHERE window_id=%s
              UNION ALL SELECT 1 FROM memory_profile_recovery_baselines WHERE window_id=%s LIMIT 1''',
              (origin,origin,origin)).fetchone()
            if not unresolved:
                # New jobs still admit each source against the owner version
                # captured before that source; missing or erased baselines are
                # excluded by _sources_at_owner_version, never fabricated.
                connection.execute('DELETE FROM memory_profile_recovery_exclusions WHERE window_id=%s',(window,))
                connection.execute('DELETE FROM memory_profile_recovery_pending WHERE window_id=%s AND lease_id=%s',
                                   (window,lease))
                return True
        # A conflict means that the owner rejected the pinned version, for
        # example after a user edit. It is terminal: never refresh the version
        # or retry the old extraction over that edit.
        if job and job[0] == 'conflict':
            _block(connection,window,lease,'owner_conflict')
            return True
        if not job or job[0] not in ('retired','done'):
            _release(connection,window,lease,delay=30)
            return True
        if any(x is None for x in job[1:]):
            _block(connection,window,lease,'missing_baseline')
            return True
        item=connection.execute('''SELECT ordinal,owner_key,owner_version,owner_protocol,fact_kind
          FROM memory_profile_extraction_items WHERE window_id=%s AND receipt IS NULL AND NOT fenced
          ORDER BY ordinal LIMIT 1 FOR UPDATE''',(origin,)).fetchone()
        if item and item[3] not in ('extract-v1','durable-v1'):
            _block(connection,window,lease,'legacy_protocol')
            return True
        if not item:
            rows=connection.execute('''SELECT ordinal,owner_version,receipt,fenced,owner_key
              FROM memory_profile_extraction_items WHERE window_id=%s ORDER BY ordinal FOR SHARE''',(origin,)).fetchall()
            base=job[1]
            history=connection.execute('''SELECT ordinal,old_key,old_version,new_key,new_version
              FROM memory_profile_intent_rebases WHERE window_id=%s ORDER BY id''',(origin,)).fetchall()
            valid=True
            expected_version=base
            confirmed_version=base
            seen_fence=False
            used=0
            for i,(ordinal,version,receipt,fenced,key) in enumerate(rows):
                changes=[h for h in history if h[0]==ordinal]
                previous_key=None
                for _,old_key,old_version,new_key,new_version in changes:
                    used+=1
                    if seen_fence or old_version!=expected_version or new_version<=old_version or (
                            previous_key is not None and old_key!=previous_key):
                        valid=False
                    expected_version=new_version
                    confirmed_version=new_version
                    previous_key=new_key
                if (ordinal!=i or version!=expected_version or previous_key is not None and key!=previous_key
                    or not ((fenced and receipt is None) or
                      (not fenced and isinstance(receipt,dict) and receipt.get('profile_version')==version+1))):
                    valid=False
                seen_fence |= fenced
                if seen_fence and receipt is not None:
                    valid=False
                if receipt is not None:
                    confirmed_version=version+1
                expected_version=version+1
            if used!=len(history):
                valid=False
            # An owner receipt after a fenced earlier intent would skip a CAS
            # version; never infer an owner state from such a sequence.
            if not valid:
                _block(connection,window,lease,'invalid_sequence')
                return True
            if window == origin:
                # A fully retired window has no successor and therefore no
                # baseline to hand off. The durable owner fences and receipts
                # are the terminal evidence; never create a self-ancestor.
                connection.execute('DELETE FROM memory_profile_recovery_pending WHERE window_id=%s AND lease_id=%s',
                                   (window,lease))
                return True
            existing=connection.execute('''SELECT origin_window_id,owner_version,dictionary_revision,config_revision
              FROM memory_profile_recovery_baselines WHERE window_id=%s''',(window,)).fetchone()
            expected=(origin,confirmed_version,job[2],config_revision)
            if existing is not None and existing!=expected:
                _block(connection,window,lease,'invalid_sequence')
                return True
            connection.execute('''INSERT INTO memory_profile_recovery_baselines
              (window_id,origin_window_id,owner_version,dictionary_revision,config_revision)
              VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',(window,)+expected)
            connection.execute('DELETE FROM memory_profile_recovery_pending WHERE window_id=%s AND lease_id=%s',
                               (window,lease))
            return True
    # Network IO is outside any transaction. Owner fence and a concurrent
    # addClaim serialize on the owner's subject lock. Repetition is safe.
    ordinal,key,expected_version,protocol,kind=item
    try:
        result=fence_extraction(app,tenant,user,key,protocol=protocol)
        receipt=result['receipt']
        valid_states=('candidate',) if kind=='hypothesis' else ('active','disputed')
        if result['state']=='committed' and (receipt['profile_version']!=expected_version+1
                                             or receipt['state'] not in valid_states
                                             or protocol=='durable-v1' and receipt['revision']!=1):
            raise ValueError('unexpected owner receipt')
    except Exception:
        with connection.transaction():
            _release(connection,window,lease,delay=10)
        return True
    with connection.transaction():
        locked=connection.execute('''SELECT 1 FROM memory_profile_recovery_pending
          WHERE window_id=%s AND lease_id=%s FOR UPDATE''',(window,lease)).fetchone()
        if not locked:
            return True
        if result['state']=='erased':
            _block(connection,window,lease,'owner_erased')
            return True
        if result['state']=='fenced':
            connection.execute('''UPDATE memory_profile_extraction_items SET fenced=true
              WHERE window_id=%s AND ordinal=%s AND receipt IS NULL''',(origin,ordinal))
        else:
            connection.execute('''UPDATE memory_profile_extraction_items SET receipt=%s
              WHERE window_id=%s AND ordinal=%s AND receipt IS NULL AND NOT fenced''',
              (Jsonb(receipt),origin,ordinal))
        _release(connection,window,lease)
    return True


def _release(connection,window,lease,delay=0):
    connection.execute('''UPDATE memory_profile_recovery_pending SET lease_id=NULL,lease_until=NULL,
      next_attempt=clock_timestamp()+(%s * interval '1 second') WHERE window_id=%s AND lease_id=%s''',
      (delay,window,lease))


def _block(connection,window,lease,reason):
    connection.execute('''UPDATE memory_profile_recovery_pending SET status='blocked',reason=%s,
      lease_id=NULL,lease_until=NULL WHERE window_id=%s AND lease_id=%s''',(reason,window,lease))
