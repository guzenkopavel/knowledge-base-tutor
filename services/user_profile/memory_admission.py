"""Authorize Memory-backed claims without holding Profile locks over HTTP."""
from dataclasses import dataclass
from hashlib import sha256
import json
import os

from services.user_profile.access import VersionConflict, lock_state
from services.user_profile.memory_evidence_client import check_ingest, check_origin, check_evidence


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).digest()


@dataclass(frozen=True)
class Admission:
    scope: tuple
    version: int
    input_hash: bytes
    dependencies: tuple


def _options():
    return os.environ.get('MEMORY_API_URL', ''), os.environ.get('PROFILE_MEMORY_ROUTES_FILE', '')


def admit(connection, identity, user, command, permission='profile.write'):
    """Pin subject state, then ask Memory about every exact input proof."""
    from services.user_profile.claims import InvalidValue
    input_ = command['input']
    if input_['basis']['type'] != 'memory':
        return None
    with connection.transaction():
        scope, state = lock_state(connection, identity, user, permission)
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
    dependencies = []
    for proof in input_['basis']['proofs']:
        body = {'user': user, 'proof': proof, 'fact': input_['fact'],
                'qualifier': input_.get('qualifier', {}), 'as_of': now, 'known_at': now}
        evidence = check_ingest(*_options(), scope[0], scope[1], body)
        if evidence is None:
            raise InvalidValue()
        dependencies.append(evidence)
    return Admission(scope, state[0], digest(input_), tuple(dependencies))


def validate_admission(connection, scope, input_, admission):
    from services.user_profile.claims import InvalidValue, UnsupportedEvidence
    if not isinstance(admission, Admission) or admission.scope != scope or admission.input_hash != digest(input_):
        raise UnsupportedEvidence()
    current = connection.execute('''SELECT profile_version FROM user_profile_state
      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)''', scope).fetchone()
    if not current or current[0] != admission.version:
        raise VersionConflict(current[0] if current else 0)
    for item in admission.dependencies:
        if connection.execute('''SELECT 1 FROM user_profile_source_barriers
          WHERE (app_id,tenant_id,user_id,source_id)=(%s,%s,%s,%s)''',
          scope + (item.dependency_id,)).fetchone():
            raise InvalidValue()


def revalidate_write(connection, identity, user, command, original, permission='profile.write'):
    """Recheck admission and local barriers after commit, before acknowledgement.

    The committed intent remains available for an idempotent retry if this
    check fails. Reads independently reauthorize the source in the meantime.
    """
    from services.user_profile.claims import InvalidValue, UnsupportedEvidence
    if original is None:
        return
    try:
        current = admit(connection, identity, user, command, permission)
        if (current.scope != original.scope or current.input_hash != original.input_hash
                or current.dependencies != original.dependencies):
            raise UnsupportedEvidence()
        with connection.transaction():
            scope, _ = lock_state(connection, identity, user, permission)
            validate_admission(connection, scope, command['input'], current)
    except InvalidValue:
        raise UnsupportedEvidence() from None


@dataclass(frozen=True)
class ReadAdmission:
    scope: tuple
    version: int
    allowed: dict


def read_hash(admission):
    from services.user_profile.claims import UnsupportedEvidence
    if not isinstance(admission, ReadAdmission):
        raise UnsupportedEvidence()
    values = [[claim, revision, [[item.dependency_id, item.source_epoch] for item in decisions]]
              for (claim, revision), decisions in sorted(admission.allowed.items())]
    return digest(values)


def admit_read(connection, identity, user, recipient=None, request=None, only_claim=None):
    """Obtain authorized decisions on current revisions outside Profile locks."""
    from services.user_profile.projection import ProjectionDenied, StaleProjection
    permission = 'profile.project' if recipient is not None else 'profile.manage'
    with connection.transaction():
        scope, state = lock_state(connection, identity, user, permission)
        if recipient is not None:
            if recipient.user != user or recipient.tenant != scope[1]:
                raise ProjectionDenied()
            grant = connection.execute('''SELECT allow_initiative,allowed_fields FROM user_profile_projection_grants
              WHERE (app_id,tenant_id,principal,user_id,persona,relation_id,channel,audience,scene_key,branch)
              =(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) FOR SHARE''',
              (scope[0], scope[1], identity.principal, user, recipient.persona, recipient.relation,
               recipient.channel, recipient.audience, recipient.scene or '', recipient.branch)).fetchone()
            if not grant or request.purpose == 'initiative' and not grant[0]:
                if request.profile_snapshot or request.cursor:
                    raise StaleProjection()
                raise ProjectionDenied()
        now = connection.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
        requested_fields = request.fields if recipient is not None and request is not None else None
        if recipient is not None and grant[1] is not None:
            requested_fields = (grant[1] if requested_fields is None
                                else [field for field in requested_fields if field in grant[1]])
        rows = connection.execute('''SELECT c.claim_id,r.revision,r.fact,r.qualifier,r.basis
          FROM user_profile_claims c JOIN user_profile_claim_revisions r
          ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
          WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
            AND r.state IN ('active','candidate','disputed') AND r.basis->>'type'='memory'
            AND (%s::text IS NULL OR c.claim_id=%s)
            AND (%s::text[] IS NULL OR r.fact->>'field'=ANY(%s::text[]))''',
            scope + (only_claim, only_claim, requested_fields, requested_fields)).fetchall()
    allowed = {}
    for claim_id, revision, fact, qualifier, basis in rows:
        eligible = []
        for proof in basis['proofs']:
            body = {'user': user, 'proof': proof, 'fact': fact, 'qualifier': qualifier,
                    'as_of': request.as_of.isoformat() if request else now,
                    'known_at': request.known_at.isoformat() if request else now}
            if recipient is None:
                result = check_origin(*_options(), scope[0], scope[1], body)
            else:
                body.update({'scope': recipient.model_dump(mode='json'), 'purpose': 'read'})
                result = check_evidence(*_options(), scope[0], scope[1], body)
            if result is not None:
                eligible.append(result)
        if eligible:
            allowed[(claim_id, revision)] = tuple(eligible)
    return ReadAdmission(scope, state[0], allowed)


def memory_visible(connection, scope, version, admission, claim_id, revision):
    from services.user_profile.claims import UnsupportedEvidence
    if not isinstance(admission, ReadAdmission) or admission.scope != scope or admission.version != version:
        raise UnsupportedEvidence()
    for item in admission.allowed.get((claim_id, revision), ()):
        if not connection.execute('''SELECT 1 FROM user_profile_source_barriers
          WHERE (app_id,tenant_id,user_id,source_id)=(%s,%s,%s,%s)''',
          scope + (item.dependency_id,)).fetchone():
            return True
    return False
