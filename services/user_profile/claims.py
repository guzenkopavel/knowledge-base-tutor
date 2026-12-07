"""Owner-entered profile claims, their revisions and version-bound pages."""
from hashlib import sha256
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from services.common.subject_scope import SubjectNotAuthorized
from services.user_profile.access import IdempotencyConflict, VersionConflict, lock_state
from services.user_profile.imports import basis_digest, import_is_valid


class InvalidValue(Exception):
    pass


class UnsupportedEvidence(Exception):
    pass


class ConfirmationRequired(Exception):
    def __init__(self, payload):
        self.payload = payload


class StaleCursor(Exception):
    pass


class ClaimNotFound(Exception):
    pass


# A confirmation has no free-form text in the public contract. Only fields for
# which accepting the displayed value has an unambiguous owner-statement meaning
# may be promoted this way; other fields require replace with an explicit fact.
CONFIRMABLE_FIELDS = {
    'music.instrument': ('fact', 'stated_fact'),
    'human.name': ('fact', 'stated_fact'),
    'human.profession': ('fact', 'stated_fact'),
    'human.expertise': ('fact', 'stated_fact'),
    'human.life_stage': ('fact', 'stated_fact'),
    'human.role': ('fact', 'stated_fact'),
    'human.project': ('fact', 'stated_fact'),
    'human.goal': ('fact', 'stated_fact'),
    'human.goal_stage': ('fact', 'stated_fact'),
    'human.value': ('fact', 'stated_fact'),
    'human.work_context': ('fact', 'stated_fact'),
    'human.episode': ('fact', 'stated_fact'),
    'human.commitment': ('fact', 'stated_fact'),
    'human.relationship': ('fact', 'stated_fact'),
    'human.language': ('preference', 'stated_preference'),
    'human.interest': ('preference', 'stated_preference'),
    'human.choice_criterion': ('preference', 'stated_preference'),
    'human.explanation_format': ('preference', 'stated_preference'),
    'human.explanation': ('preference', 'stated_preference'),
    'human.choice_format': ('preference', 'stated_preference'),
    'human.length': ('preference', 'stated_preference'),
    'human.response_pace': ('preference', 'stated_preference'),
    'human.question_count': ('preference', 'stated_preference'),
    'human.accessibility': ('preference', 'stated_preference'),
    'human.feedback_style': ('preference', 'stated_preference'),
    'human.support_mode': ('preference', 'stated_preference'),
    'human.boundary': ('preference', 'stated_preference'),
    'human.initiative': ('preference', 'stated_preference'),
}


def new_id(prefix):
    return prefix + uuid4().hex


def form_hash(input_):
    if input_['basis']['type'] == 'import':
        return basis_digest(input_['basis'])
    data = [input_['basis']['form_id'], input_['fact']['field'], input_.get('qualifier', {})]
    return sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()


def memory_hash(proof):
    return sha256(('memory-proof:' + proof).encode()).digest()


def validate_basis(connection, identity, scope, input_, admission=None):
    basis, fact = input_['basis'], input_['fact']
    if ('until_event' in fact or (fact.get('when') or {}).get('precision') == 'after_event'
            ):
        raise UnsupportedEvidence()
    if basis['type'] == 'memory':
        from services.user_profile.memory_admission import validate_admission
        validate_admission(connection, scope, input_, admission)
    if basis['type'] == 'import' and ('profile.import' not in identity.permissions or not import_is_valid(
            connection, scope, basis, fact, input_.get('qualifier', {}), identity.principal)):
        raise InvalidValue()


def matches_definition(fact, definition):
    value = fact['value']
    valid_types = {'string': (str,), 'number': (int, float), 'boolean': (bool,)}
    return (type(value) in valid_types.get(definition['value_type'], ())
            and (not definition['allowed_values'] or value in definition['allowed_values'])
            and (fact['kind'] != 'hypothesis' or definition['accept_hypothesis']))


def validate_field(connection, app_id, fact):
    row = connection.execute('''SELECT fields FROM profile_dictionary_revisions
      WHERE app_id=%s AND is_current FOR SHARE''', (app_id,)).fetchone()
    if not row:
        raise UnsupportedEvidence()
    definition = next((field for field in row[0] if field['field'] == fact['field']), None)
    if not definition:
        raise InvalidValue()
    if not matches_definition(fact, definition):
        raise InvalidValue()


def _delegated_prior(connection, intention, digest):
    row=connection.execute('''SELECT body_hash,response,erased FROM user_profile_delegated_receipts
      WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s) FOR UPDATE''',intention).fetchone()
    if not row:
        return None
    if bytes(row[0]) != digest:
        raise IdempotencyConflict()
    if row[2]:
        raise InvalidValue()
    return row[1]


def _delegated_save(connection, intention, digest, result):
    connection.execute('''INSERT INTO user_profile_delegated_receipts
      (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',intention+(digest,Jsonb(result)))


def add_claim(connection, identity, user, command, key, admission=None, expected_scope=None, delegated=False,
              merge_extracted=False):
    input_ = command['input']
    fact = input_['fact']
    digest = sha256(json.dumps(command, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()
    with connection.transaction():
        scope, state = lock_state(connection, identity, user, 'profile.write')
        if expected_scope is not None and scope[:2] != expected_scope:
            from services.common.subject_scope import SubjectNotAuthorized
            raise SubjectNotAuthorized()
        if merge_extracted and connection.execute('''SELECT 1 FROM user_profile_extraction_fences
          WHERE (app_id,tenant_id,user_id,intention_key)=(%s,%s,%s,%s)''',
          scope+(key,)).fetchone():
            raise InvalidValue()
        if delegated and not merge_extracted and connection.execute('''SELECT 1 FROM user_profile_legacy_extraction_fences
          WHERE (app_id,tenant_id,user_id,intention_key)=(%s,%s,%s,%s)''',
          scope+(key,)).fetchone():
            raise InvalidValue()
        validate_basis(connection, identity, scope, input_, admission)
        intention = scope + (identity.principal, 'addExtractedClaim' if merge_extracted else 'addUserClaim', key)
        if delegated:
            saved=_delegated_prior(connection,intention,digest)
            if saved is not None:
                return saved
        connection.execute('''DELETE FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < clock_timestamp()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            if delegated:
                _delegated_save(connection,intention,digest,prior[1])
            return prior[1]
        if command['expected_profile_version'] != state[0]:
            raise VersionConflict(state[0])
        validate_field(connection, identity.app_id, fact)
        qualifier = input_.get('qualifier', {})
        basis_hashes = ([memory_hash(proof) for proof in input_['basis']['proofs']]
                        if input_['basis']['type'] == 'memory' else [form_hash(input_)])
        for basis_hash in basis_hashes:
            if connection.execute('''SELECT 1 FROM user_profile_form_basis
              WHERE (app_id,tenant_id,user_id,basis_hash)=(%s,%s,%s,%s)''', scope + (basis_hash,)).fetchone():
                raise InvalidValue()
        version = state[0] + 1
        if merge_extracted:
            if not delegated or input_['basis']['type'] != 'memory':
                raise InvalidValue()
            matches = connection.execute('''SELECT c.claim_id,c.current_revision,r.state,r.basis,r.initiative
              FROM user_profile_claims c JOIN user_profile_claim_revisions r
                ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
              WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
                AND r.state IN ('active','candidate','disputed') AND r.fact=%s AND r.qualifier=%s
                AND r.basis->>'type'='memory' FOR UPDATE OF c''',
              scope + (Jsonb(fact),Jsonb(qualifier))).fetchall()
            if len(matches) == 1 and len(matches[0][3]['proofs']) + len(basis_hashes) <= 16:
                claim_id, revision, status, basis, initiative = matches[0]
                basis = {'type':'memory','proofs':basis['proofs'] + input_['basis']['proofs']}
                for basis_hash in basis_hashes:
                    connection.execute('''INSERT INTO user_profile_form_basis(app_id,tenant_id,user_id,basis_hash,claim_id)
                      VALUES (%s,%s,%s,%s,%s)''', scope + (basis_hash,claim_id))
                connection.execute('UPDATE user_profile_claims SET current_revision=%s WHERE claim_id=%s',
                                   (revision+1,claim_id))
                connection.execute('''INSERT INTO user_profile_claim_revisions
                  (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                  (claim_id,revision+1,version,status,Jsonb(fact),Jsonb(qualifier),Jsonb(basis),initiative))
                connection.execute('''UPDATE user_profile_state SET profile_version=%s
                  WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''',(version,)+scope)
                result = {'profile_version':version,'claim_id':claim_id,'revision':revision+1,'state':status}
                connection.execute('''INSERT INTO user_profile_intentions
                  (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',intention+(digest,Jsonb(result)))
                _delegated_save(connection,intention,digest,result)
                connection.execute('''INSERT INTO user_profile_outbox
                  (event_id,app_id,tenant_id,user_id,profile_version,kind,extraction_only)
                  VALUES (%s,%s,%s,%s,%s,%s,true)''',(new_id('evt'),)+scope+(version,'claim.updated'))
                return result
        others = connection.execute('''SELECT c.claim_id,c.current_revision,r.state,r.fact,r.qualifier,r.basis,r.initiative
          FROM user_profile_claims c JOIN user_profile_claim_revisions r
            ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
          WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
            AND r.state IN ('active','disputed') AND r.fact->>'field'=%s AND r.qualifier=%s
            AND r.basis->>'type'<>'memory'
            AND (r.basis->>'type'<>'import' OR EXISTS (SELECT 1 FROM user_profile_import_items i
              WHERE (i.app_id,i.tenant_id,i.user_id)=(c.app_id,c.tenant_id,c.user_id)
              AND i.import_id=r.basis->>'import_id' AND i.item_id=r.basis->>'item_id'
              AND i.source_revision=(r.basis->>'source_revision')::integer AND NOT i.revoked))
          FOR UPDATE OF c''', scope + (fact['field'], Jsonb(qualifier))).fetchall()
        conflict = input_['basis']['type'] != 'memory' and fact['kind'] != 'hypothesis' and any(other[3]['value'] != fact['value'] for other in others)
        status = 'candidate' if fact['kind'] == 'hypothesis' else ('disputed' if conflict else 'active')
        if conflict:
            for claim_id, revision, old_status, old_fact, old_qualifier, basis, initiative in others:
                if old_status == 'active':
                    connection.execute('UPDATE user_profile_claims SET current_revision=%s WHERE claim_id=%s',
                                       (revision + 1, claim_id))
                    connection.execute('''INSERT INTO user_profile_claim_revisions
                      (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
                      VALUES (%s,%s,%s,'disputed',%s,%s,%s,%s)''',
                      (claim_id, revision + 1, version, Jsonb(old_fact), Jsonb(old_qualifier), Jsonb(basis), initiative))
        claim_id = new_id('claim')
        connection.execute('''INSERT INTO user_profile_claims(claim_id,app_id,tenant_id,user_id,current_revision)
          VALUES (%s,%s,%s,%s,1)''', (claim_id,) + scope)
        for basis_hash in basis_hashes:
            connection.execute('''INSERT INTO user_profile_form_basis(app_id,tenant_id,user_id,basis_hash,claim_id)
              VALUES (%s,%s,%s,%s,%s)''', scope + (basis_hash, claim_id))
        connection.execute('''INSERT INTO user_profile_claim_revisions
          (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
          VALUES (%s,1,%s,%s,%s,%s,%s,'deny')''',
          (claim_id, version, status, Jsonb(fact), Jsonb(qualifier), Jsonb(input_['basis'])))
        connection.execute('''UPDATE user_profile_state SET profile_version=%s
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', (version,) + scope)
        result = {'profile_version': version, 'claim_id': claim_id, 'revision': 1, 'state': status}
        connection.execute('''INSERT INTO user_profile_intentions
          (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', intention + (digest, Jsonb(result)))
        if delegated:
            _delegated_save(connection,intention,digest,result)
        connection.execute('''INSERT INTO user_profile_outbox
          (event_id,app_id,tenant_id,user_id,profile_version,kind,extraction_only)
          VALUES (%s,%s,%s,%s,%s,%s,%s)''',
          (new_id('evt'),) + scope + (version, 'claim.created', bool(merge_extracted)))
        return result


def reconcile_group(connection, scope, field, qualifier, version):
    rows = connection.execute('''SELECT c.claim_id,c.current_revision,r.state,r.fact,r.qualifier,r.basis,r.initiative
      FROM user_profile_claims c JOIN user_profile_claim_revisions r
        ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
      WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s) AND r.state IN ('active','disputed')
        AND r.basis->>'type'<>'memory'
        AND r.fact->>'field'=%s AND r.qualifier=%s
        AND (r.basis->>'type'<>'import' OR EXISTS (SELECT 1 FROM user_profile_import_items i
          WHERE (i.app_id,i.tenant_id,i.user_id)=(c.app_id,c.tenant_id,c.user_id)
          AND i.import_id=r.basis->>'import_id' AND i.item_id=r.basis->>'item_id'
          AND i.source_revision=(r.basis->>'source_revision')::integer AND NOT i.revoked)) FOR UPDATE OF c''',
      scope + (field, Jsonb(qualifier))).fetchall()
    values = {json.dumps(row[3]['value'], ensure_ascii=False, sort_keys=True) for row in rows}
    target = 'disputed' if len(values) > 1 else 'active'
    for claim_id, rev, status, fact, qual, basis, initiative in rows:
        if status != target:
            connection.execute('UPDATE user_profile_claims SET current_revision=%s WHERE claim_id=%s', (rev + 1, claim_id))
            connection.execute('''INSERT INTO user_profile_claim_revisions
              (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
              (claim_id, rev + 1, version, target, Jsonb(fact), Jsonb(qual), Jsonb(basis), initiative))


def change_claim(connection, identity, user, claim_id, command, key, admission=None, expected_scope=None, delegated=False,
                 confirmation_probe=None, confirmation_authority=None):
    # A service delegation may propose or revise data, but cannot supply the
    # owner's explicit confirmation of an inferred hypothesis.
    if delegated and command['action'] == 'confirm':
        raise SubjectNotAuthorized()
    digest = sha256(json.dumps(command, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()
    with connection.transaction():
        scope, state = lock_state(connection, identity, user)
        if expected_scope is not None and scope[:2] != expected_scope:
            raise SubjectNotAuthorized()
        # Only a product component entrusted with relaying an explicit owner
        # confirmation may promote a hypothesis. General profile management
        # and a technical delegation are not evidence of owner consent.
        if command['action'] == 'confirm' and 'profile.confirm' not in identity.permissions:
            raise SubjectNotAuthorized()
        intention = scope + (identity.principal, 'changeUserClaim:' + claim_id, key)
        if delegated:
            saved=_delegated_prior(connection,intention,digest)
            if saved is not None:
                return saved
        connection.execute('''DELETE FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)
            AND created_at < clock_timestamp()-interval '24 hours' ''', intention)
        prior = connection.execute('''SELECT body_hash,response FROM user_profile_intentions
          WHERE (app_id,tenant_id,user_id,principal,operation,intention_key)=(%s,%s,%s,%s,%s,%s)''', intention).fetchone()
        if prior:
            if bytes(prior[0]) != digest:
                raise IdempotencyConflict()
            if delegated:
                _delegated_save(connection,intention,digest,prior[1])
            return prior[1]
        row = connection.execute('''SELECT c.current_revision,r.state,r.fact,r.qualifier,r.basis,r.initiative
          FROM user_profile_claims c JOIN user_profile_claim_revisions r
            ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
          WHERE (c.app_id,c.tenant_id,c.user_id,c.claim_id)=(%s,%s,%s,%s) FOR UPDATE OF c''',
          scope + (claim_id,)).fetchone()
        if not row or row[1] in ('forgotten', 'rejected'):
            raise ClaimNotFound()
        if command['expected_profile_version'] != state[0] or command['expected_revision'] != row[0]:
            raise VersionConflict(state[0])
        revision, status, fact, qualifier, basis, initiative = row
        version = state[0] + 1
        old_group = (fact['field'], qualifier)
        action = command['action']
        if action == 'replace':
            input_ = command['input']
            validate_basis(connection, identity, scope, input_, admission)
            validate_field(connection, identity.app_id, input_['fact'])
            hashes = ([memory_hash(proof) for proof in input_['basis']['proofs']]
                      if input_['basis']['type'] == 'memory' else [form_hash(input_)])
            for new_hash in hashes:
                if connection.execute('''SELECT 1 FROM user_profile_form_basis
                  WHERE (app_id,tenant_id,user_id,basis_hash)=(%s,%s,%s,%s)''', scope + (new_hash,)).fetchone():
                    raise InvalidValue()
            connection.execute('UPDATE user_profile_form_basis SET revoked=true WHERE claim_id=%s', (claim_id,))
            for new_hash in hashes:
                connection.execute('''INSERT INTO user_profile_form_basis(app_id,tenant_id,user_id,basis_hash,claim_id)
                  VALUES (%s,%s,%s,%s,%s)''', scope + (new_hash, claim_id))
            fact, qualifier, basis = input_['fact'], input_.get('qualifier', {}), input_['basis']
            status = 'candidate' if fact['kind'] == 'hypothesis' else 'active'
        elif action in ('forget', 'reject'):
            status = 'forgotten' if action == 'forget' else 'rejected'
            connection.execute('UPDATE user_profile_form_basis SET revoked=true WHERE claim_id=%s', (claim_id,))
        elif action == 'set_mention':
            initiative = command['initiative']
        else:  # Explicit owner confirmation of this exact candidate revision.
            rule = CONFIRMABLE_FIELDS.get(fact['field'])
            dictionary = connection.execute('''SELECT fields FROM profile_dictionary_revisions
              WHERE app_id=%s AND is_current FOR SHARE''', (identity.app_id,)).fetchone()
            definition = next((entry for entry in dictionary[0] if entry['field'] == fact['field']), None) if dictionary else None
            if (status != 'candidate' or fact['kind'] != 'hypothesis' or not rule or not definition
                    or definition['purpose'] != rule[0] or not definition['accept_hypothesis']):
                raise InvalidValue()
            if basis['type'] == 'import' and not import_is_valid(connection, scope, basis, fact, qualifier):
                raise InvalidValue()
            if basis['type'] == 'memory':
                from services.user_profile.confirmation_journal import canonical_hash, intent_id
                journal_key = canonical_hash([claim_id, key]).hex()
                payload = {'user': user, 'intent_id': intent_id(scope, identity.principal, journal_key),
                           'claim_id': claim_id, 'claim_revision': revision, 'profile_version': state[0],
                           'fact': fact, 'qualifier': qualifier, 'proofs': basis['proofs']}
                if confirmation_probe:
                    raise ConfirmationRequired(payload)
                if confirmation_authority != canonical_hash(payload):
                    raise UnsupportedEvidence()
                journal = connection.execute('''SELECT decision,evidence_hash FROM user_profile_confirmation_decisions
                  WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) FOR UPDATE''',
                  scope + (identity.principal, journal_key)).fetchone()
                if not journal or journal[0] != 'pending' or bytes(journal[1]) != confirmation_authority:
                    raise UnsupportedEvidence()
            elif basis['type'] not in ('setting', 'import'):
                raise UnsupportedEvidence()
            # Confirmation is a separate owner action. Its form ID is generated
            # here and its digest is retained as a replay barrier on erasure.
            fact = fact | {'kind': rule[1]}
            validate_field(connection, identity.app_id, fact)
            basis = {'type': 'setting', 'form_id': new_id('confirmed')}
            connection.execute('UPDATE user_profile_form_basis SET revoked=true WHERE claim_id=%s', (claim_id,))
            connection.execute('''INSERT INTO user_profile_form_basis(app_id,tenant_id,user_id,basis_hash,claim_id)
              VALUES (%s,%s,%s,%s,%s)''', scope + (form_hash({'fact': fact, 'qualifier': qualifier, 'basis': basis}), claim_id))
            status = 'active'
        connection.execute('UPDATE user_profile_claims SET current_revision=%s WHERE claim_id=%s', (revision + 1, claim_id))
        connection.execute('''INSERT INTO user_profile_claim_revisions
          (claim_id,revision,profile_version,state,fact,qualifier,basis,initiative)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
          (claim_id, revision + 1, version, status, Jsonb(fact), Jsonb(qualifier), Jsonb(basis), initiative))
        reconcile_group(connection, scope, old_group[0], old_group[1], version)
        if (fact['field'], qualifier) != old_group:
            reconcile_group(connection, scope, fact['field'], qualifier, version)
        current = connection.execute('''SELECT c.current_revision,r.state FROM user_profile_claims c
          JOIN user_profile_claim_revisions r ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
          WHERE c.claim_id=%s''', (claim_id,)).fetchone()
        connection.execute('''UPDATE user_profile_state SET profile_version=%s
          WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', (version,) + scope)
        result = {'profile_version': version, 'claim_id': claim_id, 'revision': current[0], 'state': current[1]}
        connection.execute('''INSERT INTO user_profile_intentions
          (app_id,tenant_id,user_id,principal,operation,intention_key,body_hash,response)
          VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''', intention + (digest, Jsonb(result)))
        if delegated:
            _delegated_save(connection,intention,digest,result)
        connection.execute('''INSERT INTO user_profile_outbox(event_id,app_id,tenant_id,user_id,profile_version,kind)
          VALUES (%s,%s,%s,%s,%s,%s)''', (new_id('evt'),) + scope + (version, 'claim.' + action))
        return result


def list_claims(connection, identity, user, cursor_id, limit, state_filter, admission=None, expected_scope=None,
                known_at=None):
    from datetime import timedelta
    from services.memory.temporal import temporal_match
    from services.user_profile.projection import _dt, _in_interval, _when_boundary
    from services.user_profile.memory_admission import memory_visible, read_hash

    with connection.transaction():
        scope, state = lock_state(connection, identity, user)
        if expected_scope is not None and scope[:2] != expected_scope:
            raise SubjectNotAuthorized()
        after = None
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
        if known_at is not None and known_at > now:
            raise InvalidValue()
        deadline = now + timedelta(hours=24)
        dictionary = connection.execute('''SELECT revision FROM profile_dictionary_revisions
          WHERE app_id=%s AND is_current FOR SHARE''', (identity.app_id,)).fetchone()
        if not dictionary:
            raise UnsupportedEvidence()
        dict_rev = dictionary[0]
        if cursor_id:
            cursor = connection.execute('''SELECT profile_version,dictionary_revision,state_filter,page_limit,
              after_created,after_claim_id,expires_at,evidence_hash,known_at FROM user_profile_owner_cursors
              WHERE cursor_id=%s AND (app_id,tenant_id,user_id,principal)=(%s,%s,%s,%s)
                AND expires_at>clock_timestamp()''', (cursor_id,) + scope + (identity.principal,)).fetchone()
            if (not cursor or cursor[0] != state[0] or cursor[2] != state_filter or cursor[3] != limit
                    or cursor[7] is None or bytes(cursor[7]) != read_hash(admission) or cursor[8] != known_at):
                raise StaleCursor()
            if not connection.execute('SELECT 1 FROM profile_dictionary_revisions WHERE app_id=%s AND revision=%s',
                                      (identity.app_id, cursor[1])).fetchone():
                raise StaleCursor()
            dict_rev, after = cursor[1], cursor[4:6]
            deadline = min(deadline, cursor[6])
        rows = connection.execute('''SELECT c.claim_id,r.revision,r.state,r.fact,r.qualifier,r.basis,
                 r.initiative,r.recorded_at,c.created_at,r.profile_version
          FROM user_profile_claims c JOIN user_profile_claim_revisions current
            ON (current.claim_id,current.revision)=(c.claim_id,c.current_revision)
          JOIN LATERAL (SELECT * FROM user_profile_claim_revisions h WHERE h.claim_id=c.claim_id
            AND ((%s::timestamptz IS NULL AND h.revision=c.current_revision)
              OR (%s::timestamptz IS NOT NULL AND user_profile_known_by_app(h.commit_transaction,%s,c.app_id)))
            ORDER BY h.revision DESC LIMIT 1) r ON true
          WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
            AND current.state IN ('active','candidate','disputed') AND r.state IN ('active','candidate','disputed')
            AND (%s::timestamptz IS NULL OR (current.fact=r.fact AND current.qualifier=r.qualifier AND current.basis=r.basis))
            AND (r.basis->>'type'<>'import' OR EXISTS (
              SELECT 1 FROM user_profile_import_items i
              WHERE (i.app_id,i.tenant_id,i.user_id)=(c.app_id,c.tenant_id,c.user_id)
                AND i.import_id=r.basis->>'import_id' AND i.item_id=r.basis->>'item_id'
                AND i.source_revision=(r.basis->>'source_revision')::integer AND NOT i.revoked))
          ORDER BY c.created_at,c.claim_id''', (known_at,known_at,known_at)+scope+(known_at,)).fetchall()
        rows = [row for row in rows if row[5].get('type') != 'memory'
                or memory_visible(connection, scope, state[0], admission, row[0], row[1])]
        groups = {}
        applicable = {}
        for row in rows:
            claim_id,_,status,fact,qualifier,_,_,_,created,_ = row
            for name in ('effective_at','effective_until'):
                if fact.get(name):
                    boundary = _dt(fact[name])
                    if now < boundary < deadline:
                        deadline = boundary
            if fact['kind'] == 'stated_preference':
                boundary = _when_boundary(fact,now)
                if boundary and boundary < deadline:
                    deadline = boundary
            valid = (status != 'candidate' and _in_interval(fact,created,now)
                     and (fact['kind'] != 'stated_preference' or not fact.get('when')
                          or temporal_match(fact,{'mode':'at','valid_at':now})))
            applicable[claim_id] = valid
            if valid:
                group = (fact['field'],json.dumps(qualifier,sort_keys=True,separators=(',',':')))
                groups.setdefault(group,set()).add(json.dumps(fact['value'],sort_keys=True,ensure_ascii=False))
        selected = []
        for row in rows:
            claim_id,_,status,fact,qualifier,_,_,_,created,_ = row
            group = (fact['field'],json.dumps(qualifier,sort_keys=True,separators=(',',':')))
            derived = ('candidate' if status == 'candidate' else
                       'disputed' if applicable[claim_id] and len(groups[group]) > 1 else 'active')
            if (state_filter is None or state_filter == derived) and (after is None or (created,claim_id)>tuple(after)):
                selected.append((row,derived))
        items = [{'claim_id': row[0], 'revision': row[1], 'state': derived, 'fact': row[3],
                  'qualifier': row[4], 'basis_type': row[5]['type'], 'initiative': row[6],
                  'recorded_at': row[7].isoformat(), 'created_at': row[8].isoformat(),
                  'changed_version': row[9]} for row,derived in selected[:limit]]
        from services.user_profile.commit_clock import CommitTimeUnavailable, persist_revision
        for item in items:
            try:
                item['revised_at'] = persist_revision(connection, item['claim_id'], item['revision']).isoformat()
            except CommitTimeUnavailable:
                # Legacy revisions remain manageable; clients that require a
                # proven commit time must fail closed when it is unavailable.
                pass
        next_cursor = None
        if connection.execute('SELECT clock_timestamp() >= %s',(deadline,)).fetchone()[0]:
            raise StaleCursor()
        if len(selected) > limit:
            next_cursor = new_id('cursor')
            last = selected[limit - 1][0]
            connection.execute('''INSERT INTO user_profile_owner_cursors
              (cursor_id,app_id,tenant_id,user_id,principal,profile_version,dictionary_revision,state_filter,
               page_limit,after_created,after_claim_id,expires_at,evidence_hash,known_at)
              VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
              (next_cursor,) + scope + (identity.principal, state[0], dict_rev, state_filter, limit,
                                        last[8], last[0],deadline,read_hash(admission),known_at))
        return {'profile_version': state[0], 'items': items, 'next_cursor': next_cursor}
