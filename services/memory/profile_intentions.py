"""Persistent identity and owner baseline for pending Profile delegations.

Not an API handler. Publication and acknowledgement require source validation,
owner reconciliation, and a Memory barrier; callers must implement those steps.
"""
from services.memory.events import MemoryDisabled, StaleContext, _digest
from services.memory.policies import VersionConflict, lock_authorized_session
from services.memory.profile_projection_client import _id
from services.memory.scope import ContactNotAuthorized, lock_current_identity
from services.memory.sessions import IdempotencyConflict, new_id


def stage(connection, identity, session_id, command, client_key, *, owner_version,
          owner_claim_id=None, owner_revision=None, proof_ids=(), find_only=False):
    """Return the original immutable owner plan for a retried client command."""
    operation = command.get('op')
    if (operation not in ('remember','revise','forget','set_mention') or command.get('area') != 'profile'
            or not _id(client_key) or type(owner_version) is not int or owner_version < 0
            or owner_claim_id is not None and not _id(owner_claim_id)
            or owner_revision is not None and (type(owner_revision) is not int or owner_revision < 1)
            or len(proof_ids) > 16 or any(not _id(p) for p in proof_ids)
            or len(set(proof_ids)) != len(proof_ids)):
        raise ValueError('invalid delegation plan')
    required = {'remember':{'memory.write_explicit'}, 'revise':{'memory.write_explicit','owner.manage'},
                'forget':{'owner.manage'}, 'set_mention':{'owner.manage'}}[operation]
    if not required.issubset(identity.permissions):
        raise ContactNotAuthorized()
    digest = _digest(command)
    with connection.transaction():
        lock_current_identity(connection, identity)
        session = lock_authorized_session(connection, identity, session_id)
        tenant, user, persona, branch_rev = session[:4]
        scope = (identity.app_id, tenant, user, persona)
        policy = connection.execute('''SELECT read_enabled,write_enabled,policy_epoch,write_ref
          FROM memory_pair_policies WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''', scope).fetchone()
        if identity.config.get('profile_integration') is not True:
            raise ContactNotAuthorized()
        if operation in ('remember','revise'):
            if not policy or not policy[1]:
                raise MemoryDisabled()
            if command.get('write_ref') != policy[3]:
                raise StaleContext()
        if operation == 'set_mention' and command['initiative'] == 'allow' and (not policy or not policy[1]):
            raise MemoryDisabled()
        version = connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''', scope[:3]).fetchone()[0]
        key = (identity.app_id,tenant,identity.principal,session_id,operation,client_key)
        previous = connection.execute('''SELECT command_hash,owner_key,owner_version,owner_claim_id,owner_revision,
          proof_ids,policy_epoch,branch_rev,config_revision,user_id,persona_id,
          created_at<=clock_timestamp()-interval '24 hours' AND owner_protocol='legacy',response,inline_source
          FROM memory_profile_delegation_intents WHERE
          (app_id,tenant_id,principal,session_id,operation,client_key)=(%s,%s,%s,%s,%s,%s) FOR UPDATE''', key).fetchone()
        if previous:
            if bytes(previous[0]) != digest:
                raise IdempotencyConflict()
            if (previous[6],previous[7],previous[8],previous[9],previous[10]) != (
                    policy[2],branch_rev,identity.config_revision,user,persona):
                raise StaleContext()
            return {'owner_key':previous[1],'owner_version':previous[2], 'owner_claim_id':previous[3],
                    'owner_revision':previous[4], 'proof_ids':previous[5], 'reconciliation_required':previous[11],
                    'scope':scope[:3], 'response':previous[12], 'inline_source':previous[13]}
        if find_only:
            return None
        if 'if_version' in command and command['if_version'] != version:
            raise VersionConflict(version)
        inline_source = None
        if operation in ('remember','revise') and 'inline' in command['basis']:
            from psycopg.types.json import Jsonb
            from services.memory.records import _inline_source, BasisNotAllowed
            inline = command['basis']['inline']
            if inline['speaker'] != user or inline['origin'] not in ('conversation','form'):
                raise BasisNotAllowed()
            settings=identity.config.get('profile_evidence')
            if (not isinstance(settings,dict) or settings.get('enabled') is not True
                    or session[8] == 'group' and settings.get('allow_group_source') is not True):
                raise ContactNotAuthorized()
            author = connection.execute('''SELECT 1 FROM memory_speaker_grants WHERE
              (app_id,tenant_id,principal,user_id,persona_id,channel,audience,scene_key,branch,role,speaker)=
              (%s,%s,%s,%s,%s,%s,%s,%s,%s,'user',%s) FOR SHARE''',
              (identity.app_id,tenant,identity.principal,user,persona,session[7],session[8],session[5],session[6],user)).fetchone()
            if not author:
                raise ContactNotAuthorized()
            inline_source, change = _inline_source(connection, identity, session_id, session, inline, 'profile')
            if change:
                version = connection.execute('''UPDATE memory_subject_versions SET version=version+1
                  WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''',scope[:3]).fetchone()[0]
                connection.execute('''INSERT INTO memory_outbox
                  (outbox_id,app_id,tenant_id,user_id,persona_id,version,kind,payload)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (new_id('out'),)+scope+(version,change,Jsonb({'source_id':inline_source['id'],'rev':inline_source['rev']})))
        owner_key = new_id('delegate')
        connection.execute('''INSERT INTO memory_profile_delegation_intents
          (app_id,tenant_id,user_id,persona_id,principal,session_id,operation,client_key,command_hash,
           owner_key,owner_version,owner_claim_id,owner_revision,proof_ids,policy_epoch,branch_rev,config_revision,inline_source,owner_protocol)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'durable-v1')''',
          scope+(identity.principal,session_id,operation,client_key,digest,owner_key,owner_version,
                 owner_claim_id,owner_revision,list(proof_ids),policy[2],branch_rev,identity.config_revision,
                 Jsonb(inline_source) if inline_source is not None else None))
        return {'owner_key':owner_key,'owner_version':owner_version, 'owner_claim_id':owner_claim_id,
                'owner_revision':owner_revision,'proof_ids':list(proof_ids),'reconciliation_required':False,
                'scope':scope[:3], 'response':None, 'inline_source':inline_source}


def complete(connection, identity, session_id, command, client_key, plan, owner_receipt):
    """Publish one local receipt after the owner's confirmed mutation."""
    from psycopg.types.json import Jsonb
    operation=command['op']
    expected_states={'forget':('forgotten',), 'set_mention':('active','candidate','disputed'),
                     'remember':('active','candidate','disputed'), 'revise':('active','candidate','disputed')}[operation]
    if (operation != 'remember' and owner_receipt['claim_id'] != plan['owner_claim_id']
            or owner_receipt['state'] not in expected_states
            or owner_receipt['profile_version'] != plan['owner_version'] + 1
            or operation == 'remember' and owner_receipt['revision'] != 1
            or operation != 'remember' and owner_receipt['revision'] < plan['owner_revision'] + 1
            or operation != 'forget' and not owner_receipt.get('revised_at')):
        raise StaleContext()
    with connection.transaction():
        lock_current_identity(connection, identity)
        session=lock_authorized_session(connection,identity,session_id)
        tenant,user,persona,branch_rev=session[:4]
        scope=(identity.app_id,tenant,user,persona)
        policy=connection.execute('''SELECT policy_epoch FROM memory_pair_policies
          WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR UPDATE''',scope).fetchone()
        version=connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR UPDATE''',scope[:3]).fetchone()[0]
        key=(identity.app_id,tenant,identity.principal,session_id,operation,client_key)
        row=connection.execute('''SELECT command_hash,owner_key,policy_epoch,branch_rev,config_revision,response
          FROM memory_profile_delegation_intents WHERE
          (app_id,tenant_id,principal,session_id,operation,client_key)=(%s,%s,%s,%s,%s,%s) FOR UPDATE''',key).fetchone()
        if (not row or bytes(row[0]) != _digest(command) or row[1] != plan['owner_key']
                or (row[2],row[3],row[4]) != (policy[0],branch_rev,identity.config_revision)):
            raise StaleContext()
        if operation in ('remember','revise'):
            _check_proofs(connection,identity,session,command,plan)
        if row[5] is not None:
            return row[5]
        version=connection.execute('''UPDATE memory_subject_versions SET version=version+1
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) RETURNING version''',scope[:3]).fetchone()[0]
        latest=connection.execute('''SELECT profile_version FROM memory_profile_observations
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) ORDER BY memory_version DESC LIMIT 1''',scope[:3]).fetchone()
        if not latest or latest[0] <= owner_receipt['profile_version']:
            connection.execute('''INSERT INTO memory_profile_observations
              (app_id,tenant_id,user_id,memory_version,profile_version) VALUES (%s,%s,%s,%s,%s)''',
              scope[:3]+(version,owner_receipt['profile_version']))
        receipt={'receipt_id':new_id('ack'),'stamp':{'version':version,'policy_epoch':policy[0],
                 'branch_rev':branch_rev},'applied':'accepted','area':'profile'}
        if operation in ('set_mention','remember','revise'):
            receipt.update(record_id=owner_receipt['claim_id'],record_rev=owner_receipt['revision'],
                           revised_at=owner_receipt['revised_at'])
        if plan.get('inline_source') is not None:
            receipt['source']=plan['inline_source']
        connection.execute('''UPDATE memory_profile_delegation_intents SET response=%s WHERE
          (app_id,tenant_id,principal,session_id,operation,client_key)=(%s,%s,%s,%s,%s,%s)''',(Jsonb(receipt),)+key)
        return receipt


def _check_proofs(connection, identity, session, command, plan):
    from services.memory.profile_evidence import _digest as fact_hash, _source, _valid_source
    from services.memory.records import _source_by_ref
    scope=(identity.app_id,session[0],session[1])
    settings=identity.config.get('profile_evidence')
    if not isinstance(settings,dict) or settings.get('enabled') is not True:
        raise StaleContext()
    refs=command['basis'].get('refs') or [plan['inline_source']]
    if len(refs) != len(plan['proof_ids']):
        raise StaleContext()
    for ref,proof in zip(refs,plan['proof_ids']):
        _source_by_ref(connection,identity,session,ref,'profile')
        row=connection.execute('''SELECT source_id,source_revision,source_epoch,value_hash
          FROM memory_profile_proofs WHERE (app_id,tenant_id,user_id,proof_id)=(%s,%s,%s,%s)
            AND invalidated_at IS NULL FOR SHARE''',
          scope+(proof,)).fetchone()
        source=_source(connection,*scope,ref['id'],ref['rev'])
        if (not row or (row[0],row[1]) != (ref['id'],ref['rev'])
                or bytes(row[3]) != fact_hash(command['fact'],{})
                or not _valid_source(source,scope[2],ref['rev']) or source[3] != row[2]
                or not source[4] or not source[5]
                or source[10] == 'group' and settings.get('allow_group_source') is not True):
            raise StaleContext()


def recheck_remember(connection, identity, session_id, command, plan):
    with connection.transaction():
        lock_current_identity(connection,identity)
        session=lock_authorized_session(connection,identity,session_id)
        _check_proofs(connection,identity,session,command,plan)


def attach_inline_proof(connection, identity, session_id, command, client_key):
    """After source commit, attach one proof under the locked durable intent."""
    from services.memory.commit_clock import persist_source_commit_time
    from services.memory.profile_evidence import issue
    from services.memory.records import _source_by_ref
    with connection.transaction():
        plan=stage(connection,identity,session_id,command,client_key,owner_version=0,find_only=True)
        if not plan or not plan['inline_source']:
            raise StaleContext()
        if plan['reconciliation_required']:
            from services.memory.profile_mutation_client import MutationUnavailable
            raise MutationUnavailable()
        if plan['proof_ids']:
            return plan
        ref=plan['inline_source']
        session=lock_authorized_session(connection,identity,session_id)
        _source_by_ref(connection,identity,session,ref,'profile')
        persist_source_commit_time(connection,ref['id'],ref['rev'])
        proof=issue(connection,identity.app_id,session[0],session[1],ref['id'],ref['rev'],command['fact'],{})['proof']
        connection.execute('''UPDATE memory_profile_delegation_intents SET proof_ids=%s WHERE
          (app_id,tenant_id,principal,session_id,operation,client_key)=(%s,%s,%s,%s,%s,%s)''',
          ([proof],identity.app_id,session[0],identity.principal,session_id,command['op'],client_key))
        plan['proof_ids']=[proof]
        return plan
