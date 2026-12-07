"""Proofs bound to one exact fact and a currently authorized source revision."""
from hashlib import sha256
import json
from uuid import uuid4

from services.memory.scope import ContactNotAuthorized, lock_current_identity


def _digest(fact, qualifier):
    encoded = json.dumps([fact, qualifier], sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
    return sha256(encoded).digest()


def _source(connection, app, tenant, user, source_id, revision):
    row = connection.execute('''SELECT s.current_rev,s.revoked_at,r.event,p.policy_epoch,p.read_enabled,p.write_enabled,
        memory_knowledge_time(r.commit_transaction),session.persona_id,rel.relation_id,session.channel,
        session.audience,session.scene_key,session.branch,
        EXISTS (SELECT 1 FROM memory_source_redactions d WHERE d.source_id=s.service_id),
        EXISTS (SELECT 1 FROM memory_scope_grants g WHERE
          (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)=
          (session.app_id,session.tenant_id,session.user_id,session.persona_id,session.channel,
           session.audience,session.scene_key,session.branch,s.principal)),
        EXISTS (SELECT 1 FROM memory_speaker_grants g WHERE
          (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal,g.role,g.speaker)=
          (session.app_id,session.tenant_id,session.user_id,session.persona_id,session.channel,
           session.audience,session.scene_key,session.branch,s.principal,'user',session.user_id))
      FROM memory_event_sources s
      JOIN memory_sessions session ON session.session_id=s.session_id
      JOIN memory_relationships rel ON (rel.app_id,rel.tenant_id,rel.user_id,rel.persona_id)=
        (s.app_id,s.tenant_id,s.user_id,s.persona_id)
      JOIN memory_pair_policies p ON (p.app_id,p.tenant_id,p.user_id,p.persona_id)=
        (s.app_id,s.tenant_id,s.user_id,s.persona_id)
      JOIN memory_event_revisions r ON
        (r.app_id,r.tenant_id,r.user_id,r.persona_id,r.principal,r.scene_key,r.branch,r.source_id,r.source_rev)=
        (s.app_id,s.tenant_id,s.user_id,s.persona_id,s.principal,s.scene_key,s.branch,s.source_id,%s)
      WHERE (s.app_id,s.tenant_id,s.user_id,s.service_id)=(%s,%s,%s,%s)
      FOR SHARE OF s,p,session''', (revision, app, tenant, user, source_id)).fetchone()
    if row and row[14] and row[15]:
        # Lock both grants after the initial lookup. Revocation cannot commit
        # between authorization and the publication/read decision.
        locked = connection.execute('''SELECT 1 FROM memory_event_sources s
          JOIN memory_sessions session ON session.session_id=s.session_id
          JOIN memory_scope_grants g ON
            (g.app_id,g.tenant_id,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,g.principal)=
            (session.app_id,session.tenant_id,session.user_id,session.persona_id,session.channel,
             session.audience,session.scene_key,session.branch,s.principal)
          JOIN memory_speaker_grants sg ON
            (sg.app_id,sg.tenant_id,sg.user_id,sg.persona_id,sg.channel,sg.audience,sg.scene_key,sg.branch,sg.principal,sg.role,sg.speaker)=
            (session.app_id,session.tenant_id,session.user_id,session.persona_id,session.channel,
             session.audience,session.scene_key,session.branch,s.principal,'user',session.user_id)
          WHERE s.service_id=%s FOR SHARE OF g,sg''', (source_id,)).fetchone()
        if not locked:
            return None
    return row


def _valid_source(row, user, revision):
    if not row or row[0] != revision or row[1] is not None or row[13] or not row[14] or not row[15]:
        return False
    event = row[2]
    inline = event.get('inline')
    if inline is not None:
        # The authorized user can submit an explicit conversation or form.
        # Imports, inference and another speaker do not gain user authorship
        # merely by supplying a speaker ID.
        return (isinstance(inline, dict) and inline.get('speaker') == user
                and inline.get('origin') in ('conversation','form'))
    meta, data = event.get('meta', {}), event.get('data', {})
    return (meta.get('role') == 'user' and meta.get('speaker') == user
            and meta.get('origin') == 'conversation' and data.get('kind') == 'message'
            and data.get('stage') == 'final_input')


def issue(connection, app, tenant, user, source_id, revision, fact, qualifier):
    """Called only by the trusted extractor, inside its publication transaction.

    The extractor is responsible for semantic attribution; this function enforces
    source provenance and binds its complete normalized result to the proof.
    """
    from services.memory.evidence_models import Qualifier
    from services.memory.fact_models import Fact
    fact = Fact.model_validate(fact).model_dump(mode='json', by_alias=True, exclude_none=True)
    qualifier = Qualifier.model_validate(qualifier).model_dump(mode='json', exclude_none=True)
    if fact['kind'] not in ('stated_fact', 'stated_preference', 'reported_plan', 'reported_event', 'hypothesis'):
        raise ContactNotAuthorized()
    config = connection.execute('SELECT config FROM applications WHERE app_id=%s FOR SHARE', (app,)).fetchone()
    settings = config[0].get('profile_evidence') if config else None
    connection.execute('''SELECT version FROM memory_subject_versions
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', (app,tenant,user)).fetchone()
    row = _source(connection, app, tenant, user, source_id, revision)
    if (not isinstance(settings, dict) or settings.get('enabled') is not True
            or not _valid_source(row, user, revision) or not row[5]
            or row[10] == 'group' and settings.get('allow_group_source') is not True):
        raise ContactNotAuthorized()
    digest = _digest(fact, qualifier)
    proof, dependency = 'proof'+uuid4().hex, 'dep'+uuid4().hex
    existing = connection.execute('''INSERT INTO memory_profile_proofs
      (proof_id,dependency_id,app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
      ON CONFLICT (app_id,tenant_id,user_id,source_id,source_revision,source_epoch,value_hash)
      WHERE invalidated_at IS NULL
      DO UPDATE SET source_id=EXCLUDED.source_id RETURNING proof_id,dependency_id''',
      (proof, dependency, app, tenant, user, source_id, revision, row[3], digest)).fetchone()
    return {'proof': existing[0], 'dependency_id': existing[1], 'source_epoch': row[3]}


def check(connection, identity, body, expected_scope=None):
    scope = body['scope']
    with connection.transaction():
        lock_current_identity(connection, identity)
        if (scope['tenant'] not in identity.tenants or scope['user'] != body['user']
                or expected_scope is not None and expected_scope != (identity.app_id, scope['tenant'])):
            raise ContactNotAuthorized()
        granted = connection.execute('''SELECT 1 FROM memory_scope_grants g JOIN memory_relationships r
          ON (r.app_id,r.tenant_id,r.user_id,r.persona_id)=(g.app_id,g.tenant_id,g.user_id,g.persona_id)
          WHERE (g.app_id,g.tenant_id,g.principal,g.user_id,g.persona_id,g.channel,g.audience,g.scene_key,g.branch,r.relation_id)=
          (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE OF g,r''',
          (identity.app_id,scope['tenant'],identity.principal,body['user'],scope['persona'],scope['channel'],
           scope['audience'],scope['scene'] or '',scope['branch'],scope['relation'])).fetchone()
        if not granted:
            raise ContactNotAuthorized()
        connection.execute('''SELECT version FROM memory_subject_versions
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''',
          (identity.app_id,scope['tenant'],body['user'])).fetchone()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if body['known_at'] > body['as_of'] or body['as_of'] > now:
            raise ValueError('invalid evidence time')
        settings = identity.config.get('profile_evidence')
        if not isinstance(settings, dict) or settings.get('enabled') is not True:
            return {'eligible': False}
        proof = connection.execute('''SELECT dependency_id,source_id,source_revision,source_epoch,value_hash,
          memory_knowledge_time(commit_transaction)
          FROM memory_profile_proofs WHERE (app_id,tenant_id,user_id,proof_id)=(%s,%s,%s,%s)
            AND invalidated_at IS NULL FOR SHARE''',
          (identity.app_id,scope['tenant'],body['user'],body['proof'])).fetchone()
        if not proof or bytes(proof[4]) != _digest(body['fact'],body['qualifier']) or proof[5] > body['known_at']:
            return {'eligible': False}
        row = _source(connection, identity.app_id, scope['tenant'], body['user'], proof[1], proof[2])
        if (not _valid_source(row, body['user'], proof[2]) or not row[4]
                or body['purpose'] == 'ingest' and (not row[5] or row[3] != proof[3])
                or row[6] > body['known_at']
                or row[10] == 'group' and settings.get('allow_group_source') is not True
                or scope['audience'] == 'group' and settings.get('allow_group_destination') is not True):
            return {'eligible': False}
        predecessors = connection.execute('''SELECT source_id,source_revision
          FROM memory_profile_proof_predecessors WHERE proof_id=%s ORDER BY source_id,source_revision''',
          (body['proof'],)).fetchall()
        for source_id, revision in predecessors:
            predecessor = _source(connection, identity.app_id, scope['tenant'], body['user'], source_id, revision)
            if (not _valid_source(predecessor, body['user'], revision) or not predecessor[4]
                    or predecessor[6] > body['known_at']):
                return {'eligible': False}
        source_scope = (row[7],row[8],row[9],row[10],row[11],row[12])
        request_scope = (scope['persona'],scope['relation'],scope['channel'],scope['audience'],scope['scene'] or '',scope['branch'])
        if body['purpose'] == 'ingest' and source_scope != request_scope:
            return {'eligible': False}
        return {'eligible': True, 'dependency_id': proof[0], 'source_epoch': proof[3]}


def check_ingest(connection, identity, body, app, tenant, purpose='ingest'):
    """Resolve an ingest scope from Memory's proof registry and authorize it.

    Neither the resolved scope nor a reason for ineligibility is returned.
    The ordinary scoped check revalidates and locks the source before returning.
    """
    with connection.transaction():
        lock_current_identity(connection, identity)
        if app != identity.app_id or tenant not in identity.tenants:
            raise ContactNotAuthorized()
        origin = connection.execute('''SELECT s.persona_id,r.relation_id,session.channel,session.audience,
          session.scene_key,session.branch FROM memory_profile_proofs p
          JOIN memory_event_sources s ON s.service_id=p.source_id
          JOIN memory_sessions session ON session.session_id=s.session_id
          JOIN memory_relationships r ON (r.app_id,r.tenant_id,r.user_id,r.persona_id)=
            (s.app_id,s.tenant_id,s.user_id,s.persona_id)
          WHERE (p.app_id,p.tenant_id,p.user_id,p.proof_id)=(%s,%s,%s,%s)''',
          (app, tenant, body['user'], body['proof'])).fetchone()
        if not origin:
            return {'eligible': False}
        persona, relation, channel, audience, scene, branch = origin
        scope = {'tenant': tenant, 'user': body['user'], 'persona': persona, 'relation': relation,
                 'channel': channel, 'audience': audience, 'scene': scene or None, 'branch': branch}
        try:
            return check(connection, identity, body | {'scope': scope, 'purpose': purpose}, (app, tenant))
        except ContactNotAuthorized:
            # A valid-looking proof must not reveal an otherwise hidden scope.
            return {'eligible': False}
