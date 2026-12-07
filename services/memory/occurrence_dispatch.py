"""Internal dispatcher reads with an owner-validated initiative snapshot.

No external channel is called here. Claim/ack and the public route are separate.
"""
from datetime import time, timedelta

from services.memory.events import StaleContext
from services.memory.occurrence_attempts import AttemptConflict, acknowledge, claim as reserve
from services.memory.occurrence_candidates import due_candidates
from services.memory.occurrence_time import ReminderTime, send_deadline
from services.memory.policy_definitions import resolve_policy
from services.memory.profile_changes import _locked
from services.memory.profile_projection_client import capture, fetch
from services.memory.scope import ContactNotAuthorized, lock_current_identity


class OccurrenceNotFound(Exception):
    pass


def _unavailable_claim(connection, identity, session, scope, occurrence, requested_rev):
    """Distinguish a stale visible occurrence from a forgotten or hidden one."""
    from services.memory.occurrence_identity import occurrence_id
    from services.memory.occurrence_time import AmbiguousReminderTime, reminder_time
    from services.memory.records import BasisNotAllowed, _authorize_reminder
    policy=connection.execute('''SELECT write_enabled FROM memory_pair_policies
      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()
    if not policy or not policy[0]:
        raise ContactNotAuthorized()
    rows=connection.execute('''SELECT m.record_id,m.current_rev,current.fact,old.fact
      FROM memory_records m JOIN memory_record_revisions current
        ON (current.record_id,current.rev)=(m.record_id,m.current_rev)
      JOIN memory_record_revisions old ON old.record_id=m.record_id AND old.rev=%s
      WHERE (m.app_id,m.tenant_id,m.user_id,m.persona_id)=(%s,%s,%s,%s)
        AND m.area='relation' AND m.revoked_at IS NULL AND m.initiative='allow'
        AND current.source_status='explicit' AND current.fact->>'kind'='reminder_request'
      FOR SHARE OF m''',(requested_rev,)+scope).fetchall()
    for record_id,rev,fact,old_fact in rows:
        try:
            if occurrence_id(scope,record_id,reminder_time(old_fact).due_at)!=occurrence:
                continue
            refs=[{'id':source,'rev':source_rev} for source,source_rev in connection.execute(
                'SELECT source_id,source_rev FROM memory_record_basis WHERE record_id=%s AND record_rev=%s',
                (record_id,rev)).fetchall()]
            _authorize_reminder(connection,identity,session,scope,'relation',fact,refs,action='dispatch')
        except (AmbiguousReminderTime,BasisNotAllowed):
            continue
        raise AttemptConflict()
    raise OccurrenceNotFound()


def poll(connection, identity, session_id, limit=25):
    if 'product.dispatch' not in identity.permissions:
        raise ContactNotAuthorized()
    # Owner calls happen outside the Memory transaction. The snapshot and
    # local authority are rechecked after selection and before returning.
    profile=capture(connection,identity,session_id,{'purpose':'initiative','view':{'mode':'live'}})
    with connection.transaction():
        session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
        if profile is not None and (profile.scope!=scope or profile.stamp!=stamp or now>=profile.expires):
            raise StaleContext()
        items=due_candidates(connection,identity,session_id,now,limit)
    if profile is not None:
        fresh=fetch(profile.scope,profile.stamp,profile.request,profile.snapshot)
        if (fresh.version,fresh.dictionary,fresh.value_hash)!=(profile.version,profile.dictionary,profile.value_hash):
            raise StaleContext()
    with connection.transaction():
        session2,scope2,stamp2,now2,fingerprint2=_locked(connection,identity,session_id)
        if (scope2!=scope or stamp2!=stamp or fingerprint2!=fingerprint
                or profile is not None and now2>=fresh.expires):
            raise StaleContext()
        # Quiet hours, lease and deadline may change without any version bump.
        current=due_candidates(connection,identity,session_id,now2,limit)
        if current!=items:
            raise StaleContext()
        return {'state':'polled','as_of':now2.isoformat(), 'items':[
            {'occurrence_id':x['occurrence_id'],'record_rev':x['record_rev'],
             'due_at':x['due_at'].isoformat(),'deliver_before':x['deliver_before'].isoformat()} for x in items]}


def claim(connection, identity, session_id, occurrence_id, record_rev, attempt_id):
    if 'product.dispatch' not in identity.permissions:
        raise ContactNotAuthorized()
    profile=capture(connection,identity,session_id,{'purpose':'initiative','view':{'mode':'live'}})
    with connection.transaction():
        session,scope,stamp,now,fingerprint=_locked(connection,identity,session_id)
        if profile is not None and (profile.scope!=scope or profile.stamp!=stamp or now>=profile.expires):
            raise StaleContext()
        items=due_candidates(connection,identity,session_id,now,target=occurrence_id,for_claim=True)
        if not items:
            _unavailable_claim(connection,identity,session,scope,occurrence_id,record_rev)
        item=items[0]
        if item['record_rev']!=record_rev:
            raise AttemptConflict()
    if profile is not None:
        fresh=fetch(profile.scope,profile.stamp,profile.request,profile.snapshot)
        if (fresh.version,fresh.dictionary,fresh.value_hash)!=(profile.version,profile.dictionary,profile.value_hash):
            raise StaleContext()
    with connection.transaction():
        session2,scope2,stamp2,now2,fingerprint2=_locked(connection,identity,session_id)
        if (scope2!=scope or stamp2!=stamp or fingerprint2!=fingerprint
                or profile is not None and now2>=fresh.expires):
            raise StaleContext()
        current=due_candidates(connection,identity,session_id,now2,target=occurrence_id,for_claim=True)
        if current != [item]:
            raise StaleContext()
        policy_ref=connection.execute('''SELECT policy_ref FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''',scope).fetchone()[0]
        settings=resolve_policy(identity.config,policy_ref)['reminders']
        quiet=settings['quiet_hours']
        lease=now2+timedelta(seconds=30)
        if profile is not None:
            lease=min(lease,fresh.expires)
        window=ReminderTime(item['due_at'],item['deliver_before'],quiet['zone'])
        deadline=send_deadline(window,now2,lease,quiet['zone'],time.fromisoformat(quiet['start']),
                               time.fromisoformat(quiet['end']))
        deadline=reserve(connection,scope,occurrence_id,item['record_id'],item['due_at'],attempt_id,
                         identity.principal,session_id,session2[7],record_rev,item['policy_epoch'],
                         now2,deadline,item['deliver_before'])
        if connection.execute('SELECT clock_timestamp()').fetchone()[0] >= deadline:
            raise StaleContext()
        return {'state':'handed_off','attempt_id':attempt_id,'channel':session2[7],
                'item':{'occurrence_id':occurrence_id,'record_rev':record_rev,
                        'due_at':item['due_at'].isoformat(),'deliver_before':item['deliver_before'].isoformat()},
                'send_before':deadline.isoformat(),'content':item['content']}


def ack(connection, identity, session_id, occurrence_id, attempt_id, outcome, receipt=None):
    """Reconcile a bound attempt without reopening revoked reminder contents."""
    if 'product.dispatch' not in identity.permissions:
        raise ContactNotAuthorized()
    with connection.transaction():
        lock_current_identity(connection,identity)
        # Binding columns are immutable. Read them before locking policy, but
        # let acknowledge() lock and recheck the attempt only afterwards;
        # claim takes policy before attempt and must not deadlock with ack.
        row=connection.execute('''SELECT a.tenant_id,a.channel,a.policy_epoch,s.user_id,s.persona_id,
            s.audience,s.scene_key,s.branch
          FROM memory_occurrence_attempts a JOIN memory_sessions s ON s.session_id=a.session_id
            AND s.app_id=a.app_id AND s.tenant_id=a.tenant_id
          WHERE a.app_id=%s AND a.tenant_id=ANY(%s) AND a.session_id=%s
            AND a.occurrence_id=%s AND a.attempt_id=%s AND a.principal=%s''',
          (identity.app_id,sorted(identity.tenants),session_id,occurrence_id,attempt_id,identity.principal)).fetchone()
        if not row:
            raise OccurrenceNotFound()
        tenant,channel,epoch,user,persona,audience,scene,branch=row
        current=connection.execute('''SELECT 1 FROM memory_pair_policies p JOIN memory_scope_grants g
          ON (g.app_id,g.tenant_id,g.user_id,g.persona_id)=(p.app_id,p.tenant_id,p.user_id,p.persona_id)
          JOIN memory_occurrences o ON (o.app_id,o.tenant_id,o.user_id,o.persona_id)
            =(p.app_id,p.tenant_id,p.user_id,p.persona_id)
          JOIN memory_records m ON m.record_id=o.record_id
          JOIN memory_occurrence_attempts a ON (a.app_id,a.tenant_id,a.occurrence_id)
            =(o.app_id,o.tenant_id,o.occurrence_id)
          WHERE (p.app_id,p.tenant_id,p.user_id,p.persona_id)=(%s,%s,%s,%s)
            AND p.read_enabled AND p.write_enabled AND p.policy_epoch=%s
            AND (g.principal,g.channel,g.audience,g.scene_key,g.branch)=(%s,%s,%s,%s,%s)
            AND a.attempt_id=%s AND a.occurrence_id=%s AND m.current_rev=a.record_rev
            AND m.revoked_at IS NULL AND m.initiative='allow'
          FOR SHARE OF p,g,m''',
          (identity.app_id,tenant,user,persona,epoch,identity.principal,channel,audience,scene,branch,
           attempt_id,occurrence_id)).fetchone()
        if current:
            from services.memory.policies import lock_authorized_session
            from services.memory.records import BasisNotAllowed, _authorize_reminder
            session=lock_authorized_session(connection,identity,session_id)
            record=connection.execute('''SELECT m.record_id,m.current_rev,r.fact FROM memory_occurrences o
              JOIN memory_records m ON m.record_id=o.record_id
              JOIN memory_record_revisions r ON (r.record_id,r.rev)=(m.record_id,m.current_rev)
              WHERE (o.app_id,o.tenant_id,o.occurrence_id)=(%s,%s,%s)''',
              (identity.app_id,tenant,occurrence_id)).fetchone()
            refs=[{'id':source,'rev':rev} for source,rev in connection.execute('''SELECT source_id,source_rev
              FROM memory_record_basis WHERE record_id=%s AND record_rev=%s ORDER BY source_id''',
              record[:2]).fetchall()]
            try:
                _authorize_reminder(connection,identity,session,(identity.app_id,tenant,user,persona),
                                    'relation',record[2],refs,action='dispatch')
                from services.memory.occurrence_candidates import _condition_allows
                now=connection.execute('SELECT clock_timestamp()').fetchone()[0]
                if not _condition_allows(connection,identity,session_id,session,record[0],record[1],record[2],now):
                    current=None
            except BasisNotAllowed:
                current=None
        if not current and (outcome=='unknown' or not receipt):
            raise AttemptConflict()
        result=acknowledge(connection,identity.app_id,tenant,occurrence_id,attempt_id,identity.principal,outcome,receipt)
        return {'state':result,'attempt_id':attempt_id,'occurrence_id':occurrence_id}
