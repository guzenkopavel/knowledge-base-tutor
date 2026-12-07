"""Revoke a source locally and deliver its durable Profile invalidations."""
import os

import requests
from psycopg.types.json import Jsonb

from services.memory.events import _digest
from services.memory.forget import forget_source
from services.memory.policies import lock_authorized_session
from services.memory.profile_mutation_client import MutationUnavailable
from services.memory.profile_notice_worker import send_notice
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict
from services.user_profile.notice_worker import read_routes


def _intent(connection, identity, session_id, command, key):
    digest=_digest(command)
    with connection.transaction():
        lock_current_identity(connection,identity)
        session=lock_authorized_session(connection,identity,session_id)
        tenant,user,persona=session[:3]
        scope=(identity.app_id,tenant,user,persona)
        if identity.config.get('profile_integration') is not True:
            raise ContactNotAuthorized()
        # Serialize creation, including two first calls with the same key.
        connection.execute('''SELECT 1 FROM memory_pair_policies WHERE
          (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''',scope).fetchone()
        connection.execute('''SELECT 1 FROM memory_subject_versions WHERE
          (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''',scope[:3]).fetchone()
        intent_key=(identity.app_id,tenant,identity.principal,session_id,key)
        prior=connection.execute('''SELECT command_hash,user_id,persona_id,source_id,notice_ids,receipt,owner_verified
          FROM memory_profile_source_forget_intents WHERE
          (app_id,tenant_id,principal,session_id,client_key)=(%s,%s,%s,%s,%s) FOR UPDATE''',intent_key).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            if (prior[1],prior[2]) != (user,persona):
                raise ContactNotAuthorized()
            return scope,prior[3],prior[4],prior[5],prior[6]
        receipt=forget_source(connection,identity,session_id,command,key)
        source_id=command['target']['source']['id']
        notices=connection.execute('''WITH RECURSIVE descendants(id) AS (
            SELECT %s::text UNION SELECT d.derived_id FROM memory_source_dependencies d
              JOIN descendants x ON d.basis_id=x.id
          ), latest AS (
            SELECT DISTINCT ON (p.dependency_id) n.event_id,p.dependency_id
            FROM memory_profile_proofs p JOIN descendants d ON d.id=p.source_id OR EXISTS (
              SELECT 1 FROM memory_profile_proof_predecessors parent
              WHERE parent.proof_id=p.proof_id AND parent.source_id=d.id)
            JOIN memory_profile_source_notices n ON n.dependency_id=p.dependency_id
              AND (n.app_id,n.tenant_id,n.user_id)=(p.app_id,p.tenant_id,p.user_id)
              AND n.action='forgotten'
            WHERE (p.app_id,p.tenant_id,p.user_id)=(%s,%s,%s)
            ORDER BY p.dependency_id,n.created_at DESC,n.event_id DESC
          ) SELECT event_id FROM latest ORDER BY event_id''',(source_id,)+scope[:3]).fetchall()
        ids=[row[0] for row in notices]
        dependencies=connection.execute('''WITH RECURSIVE descendants(id) AS (
            SELECT %s::text UNION SELECT d.derived_id FROM memory_source_dependencies d
              JOIN descendants x ON d.basis_id=x.id
          ) SELECT count(DISTINCT p.proof_id) FROM memory_profile_proofs p JOIN descendants d ON d.id=p.source_id OR EXISTS (
            SELECT 1 FROM memory_profile_proof_predecessors parent
            WHERE parent.proof_id=p.proof_id AND parent.source_id=d.id)
          WHERE (p.app_id,p.tenant_id,p.user_id)=(%s,%s,%s)''',(source_id,)+scope[:3]).fetchone()[0]
        if len(ids) != dependencies:
            raise MutationUnavailable()
        connection.execute('''INSERT INTO memory_profile_source_forget_intents
          (app_id,tenant_id,principal,session_id,client_key,command_hash,user_id,persona_id,source_id,notice_ids,receipt)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
          intent_key+(digest,user,persona,source_id,ids,Jsonb(receipt)))
        return scope,source_id,ids,receipt,False


def _check_current(connection, identity, session_id, scope, source_id):
    with connection.transaction():
        lock_current_identity(connection,identity)
        session=lock_authorized_session(connection,identity,session_id)
        if tuple(session[:3]) != scope[1:] or identity.config.get('profile_integration') is not True:
            raise ContactNotAuthorized()
        row=connection.execute('''SELECT 1 FROM memory_event_sources s
          JOIN memory_sessions original ON original.session_id=s.session_id
          JOIN memory_scope_grants g ON
            (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)=
            (original.app_id,original.tenant_id,original.user_id,original.persona_id,original.channel,
             original.audience,original.scene_key,original.branch,%s)
          WHERE (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.service_id)=(%s,%s,%s,%s,%s)
            AND s.revoked_at IS NOT NULL FOR SHARE OF s,g''',
          (identity.principal,)+scope+(source_id,)).fetchone()
        if not row:
            raise ContactNotAuthorized()


def forget_profile_source(connection, identity, session_id, command, key):
    scope,source_id,ids,receipt,verified=_intent(connection,identity,session_id,command,key)
    app,tenant,user=scope[:3]
    if verified:
        _check_current(connection,identity,session_id,scope,source_id)
        return receipt
    try:
        token=read_routes(os.environ['MEMORY_PROFILE_ROUTES_FILE']).get((app,tenant))
        root=os.environ['USER_PROFILE_API_URL']
        if not token:
            raise ValueError('missing route')
        for event in ids:
            with connection.transaction():
                row=connection.execute('''SELECT user_id,dependency_id,source_revision,source_epoch,action,delivered_at
                  FROM memory_profile_source_notices WHERE event_id=%s AND (app_id,tenant_id,user_id)=(%s,%s,%s)
                  FOR SHARE''',(event,app,tenant,user)).fetchone()
                if not row:
                    raise ValueError('missing durable notice')
            if row[5] is None:
                body={'event_id':event,'user':row[0],'source_id':row[1],
                      'source_revision':row[2],'source_epoch':row[3],'action':row[4]}
                send_notice(root,token,body,event,app,tenant)
                with connection.transaction():
                    connection.execute('''UPDATE memory_profile_source_notices SET delivered_at=clock_timestamp(),
                      lease_id=NULL,lease_until=NULL WHERE event_id=%s AND delivered_at IS NULL''',(event,))
        if not ids:
            # Even an empty dependency set must check the mandatory owner.
            response=requests.get(root.rstrip('/')+'/v1/users/'+user+'/access',
                headers={'Authorization':'Bearer '+token,'X-Expected-App':app,'X-Expected-Tenant':tenant},
                timeout=(5,20),allow_redirects=False)
            if response.status_code != 200:
                raise ValueError('owner unavailable')
            value=response.json()
            if (not isinstance(value,dict) or set(value) != {'profile_version','access'}
                    or type(value['profile_version']) is not int or value['profile_version'] < 0
                    or not isinstance(value['access'],dict)):
                raise ValueError('invalid owner response')
        with connection.transaction():
            connection.execute('''UPDATE memory_profile_source_forget_intents SET owner_verified=true
              WHERE (app_id,tenant_id,principal,session_id,client_key)=(%s,%s,%s,%s,%s)''',
              (app,tenant,identity.principal,session_id,key))
    except (requests.RequestException,OSError,ValueError,KeyError):
        raise MutationUnavailable() from None
    _check_current(connection,identity,session_id,scope,source_id)
    return receipt
