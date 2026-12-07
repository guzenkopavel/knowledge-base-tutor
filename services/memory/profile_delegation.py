"""Delegation of profile control using a durable, idempotent owner intent."""
from services.memory.events import StaleContext
from services.memory.profile_intentions import complete, stage, recheck_remember, attach_inline_proof
from services.memory.profile_mutation_client import submit, lookup, MutationUnavailable
from services.memory.profile_projection_client import capture
from services.memory.records import RecordNotFound


def _target(projection, record_id):
    selected=[f for f in projection.features if f['view_id']==record_id]
    if len(selected)>1:
        raise StaleContext()
    if selected:
        return selected[0]['view_id'],selected[0]['revision']
    # Owner management may include candidates and excluded fields that must
    # never be put in a conversational projection. Use only their identifier
    # and revision; the owner enforces its own management permission.
    app,tenant,user=projection.scope[:3]
    result=lookup(app,tenant,user,record_id)
    if result is None:
        raise RecordNotFound()
    if result[0] != projection.version:
        raise StaleContext()
    return record_id,result[1]


def write(connection, identity, session_id, body, key):
    plan=stage(connection,identity,session_id,body,key,owner_version=0,find_only=True)
    if plan is None:
        projection=capture(connection,identity,session_id,{'purpose':'direct_answer'})
        if projection is None:
            raise MutationUnavailable()
        target=None
        if body['op'] == 'revise':
            target=_target(projection,body['record_id'])
        proofs=[]
        if 'refs' in body['basis']:
            from services.memory.profile_evidence import issue
            from services.memory.policies import lock_authorized_session
            from services.memory.scope import lock_current_identity
            from services.memory.records import _source_by_ref
            with connection.transaction():
                lock_current_identity(connection,identity)
                session=lock_authorized_session(connection,identity,session_id)
                for ref in body['basis']['refs']:
                    _source_by_ref(connection,identity,session,ref,'profile')
                    proofs.append(issue(connection,identity.app_id,session[0],session[1],
                                        ref['id'],ref['rev'],body['fact'],{})['proof'])
        if len(set(proofs)) != len(proofs):
            raise StaleContext()
        plan=stage(connection,identity,session_id,body,key,owner_version=projection.version,proof_ids=proofs,
                   owner_claim_id=target[0] if target else None,
                   owner_revision=target[1] if target else None)
    if plan['inline_source'] is not None and not plan['proof_ids']:
        plan=attach_inline_proof(connection,identity,session_id,body,key)
    if plan['response'] is not None:
        recheck_remember(connection,identity,session_id,body,plan)
        return plan['response']
    if plan['reconciliation_required']:
        raise MutationUnavailable()
    app,tenant,user=plan['scope']
    mutation={'expected_profile_version':plan['owner_version'],
              'input':{'fact':body['fact'],'basis':{'type':'memory','proofs':plan['proof_ids']}}}
    if body['op'] == 'revise':
        mutation.update(action='replace',expected_revision=plan['owner_revision'])
    receipt=submit(app,tenant,user,mutation,plan['owner_key'],plan['owner_claim_id'])
    return complete(connection,identity,session_id,body,key,plan,receipt)


def control(connection, identity, session_id, body, key):
    operation=body['op']
    target=body['target'].get('record_id') if operation == 'forget' else body['record_id']
    if target is None:
        from services.memory.profile_source_forget import forget_profile_source
        return forget_profile_source(connection,identity,session_id,body,key)
    plan=stage(connection,identity,session_id,body,key,owner_version=0,find_only=True)
    if plan is None:
        projection=capture(connection,identity,session_id,{'purpose':'direct_answer'})
        if projection is None:
            raise MutationUnavailable()
        target_id,target_revision=_target(projection,target)
        plan=stage(connection,identity,session_id,body,key,owner_version=projection.version,
                   owner_claim_id=target_id,owner_revision=target_revision)
    if plan['response'] is not None:
        return plan['response']
    if plan['reconciliation_required']:
        raise MutationUnavailable()
    app,tenant,user=plan['scope']
    mutation={'action':operation,'expected_profile_version':plan['owner_version'],
              'expected_revision':plan['owner_revision']}
    if operation == 'set_mention':
        mutation['initiative']=body['initiative']
    receipt=submit(app,tenant,user,mutation,plan['owner_key'],plan['owner_claim_id'])
    return complete(connection,identity,session_id,body,key,plan,receipt)
