"""Coordinate an owner confirmation with Memory's source-revocation boundary."""
import os

from services.common.subject_scope import SubjectNotAuthorized
from services.user_profile.access import IdempotencyConflict, lock_state
from services.user_profile.claims import ConfirmationRequired, UnsupportedEvidence, change_claim
from services.user_profile.confirmation_journal import canonical_hash, coordinator_guard, decide, register, resolved
from services.user_profile.confirmation_transport import prepare, resolve
from services.user_profile.memory_evidence_client import EvidenceUnavailable
from services.user_profile.notice_worker import read_routes


def confirm(connect, identity, user, claim_id, command, key, expected_scope):
    """Choose the Profile decision atomically with its claim revision.

    No source content is retained in the recovery journal. If an outcome is
    unknown, callers receive an unavailable error and recovery owns the intent.
    """
    if 'profile.confirm' not in identity.permissions:
        raise SubjectNotAuthorized()
    with connect() as db, db.transaction():
        scope, _ = lock_state(db, identity, user)
        if expected_scope is not None and scope[:2] != expected_scope:
            raise SubjectNotAuthorized()
    journal_key = canonical_hash([claim_id, key]).hex()
    digest = canonical_hash(command)
    with connect() as guard:
        guard.autocommit = True
        with coordinator_guard(guard, scope, identity.principal, journal_key):
            with connect() as db, db.transaction():
                current, _ = lock_state(db, identity, user)
                if current != scope:
                    raise SubjectNotAuthorized()
                prior = db.execute('''SELECT claim_id,intent_id,command_hash,evidence_hash,decision,resolved_at
                  FROM user_profile_confirmation_decisions
                  WHERE (app_id,tenant_id,user_id,principal,intention_key)=(%s,%s,%s,%s,%s) FOR UPDATE''',
                  scope + (identity.principal, journal_key)).fetchone()
                if prior and (prior[0] != claim_id or bytes(prior[2]) != digest):
                    raise IdempotencyConflict()
                if prior and prior[4] == 'pending':
                    decide(db, scope, identity.principal, journal_key, 'abort')
                    prior = (*prior[:4], 'abort', prior[5])
            if prior:
                _finish(connect, scope, identity.principal, journal_key, prior[1], bytes(prior[3]), prior[4], prior[5])
                if prior[4] != 'commit':
                    raise UnsupportedEvidence()
                with connect() as db:
                    return change_claim(db, identity, user, claim_id, command, key, expected_scope=expected_scope)

            try:
                with connect() as db:
                    return change_claim(db, identity, user, claim_id, command, key,
                                        expected_scope=expected_scope, confirmation_probe=True)
            except ConfirmationRequired as required:
                payload = required.payload
            evidence_hash = canonical_hash(payload)
            with connect() as db, db.transaction():
                current, _ = lock_state(db, identity, user)
                if current != scope:
                    raise SubjectNotAuthorized()
                register(db, scope, identity.principal, journal_key, claim_id, digest, evidence_hash)
            try:
                root, token = _route(scope)
                if prepare(root, token, scope[0], scope[1], payload) != 'prepared':
                    raise UnsupportedEvidence()
                with connect() as db, db.transaction():
                    result = change_claim(db, identity, user, claim_id, command, key, expected_scope=expected_scope,
                                          confirmation_authority=evidence_hash)
                    decide(db, scope, identity.principal, journal_key, 'commit')
            except Exception:
                try:
                    with connect() as db, db.transaction():
                        decide(db, scope, identity.principal, journal_key, 'abort')
                except IdempotencyConflict:
                    # The Profile commit may have succeeded before its reply
                    # was lost. Its durable decision must win over abort.
                    raise EvidenceUnavailable('Memory confirmation decision is unresolved') from None
                # Recovery will fence a prepare whose response was lost.
                raise
            _finish(connect, scope, identity.principal, journal_key, payload['intent_id'], evidence_hash, 'commit', None)
            return result


def _route(scope):
    try:
        root = os.environ['MEMORY_API_URL']
        token = read_routes(os.environ['PROFILE_MEMORY_ROUTES_FILE']).get(scope[:2])
        if not token:
            raise ValueError('missing route')
        return root, token
    except (KeyError, OSError, ValueError):
        raise EvidenceUnavailable('Memory confirmation participant unavailable') from None


def _finish(connect, scope, principal, journal_key, intent, digest, decision, already_resolved):
    if already_resolved is not None:
        return
    root, token = _route(scope)
    state = resolve(root, token, scope[0], scope[1], scope[2], intent, digest, decision)
    if state != ('committed' if decision == 'commit' else 'aborted'):
        raise EvidenceUnavailable('Memory confirmation decision is unresolved')
    with connect() as db, db.transaction():
        resolved(db, scope, principal, journal_key, decision)
