"""Public User Profile facade."""
import logging
import re
from contextlib import nullcontext
from typing import Annotated, Literal, Union

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
import psycopg

from services.common.http_auth import _error, require_permission
from services.common.subject_scope import SubjectNotAuthorized
from services.memory.scope import ContactNotAuthorized, lock_current_identity

router = APIRouter(prefix='/v1')
ID = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')]


class PersonalProjection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    tenant: ID
    user: ID
    persona: ID
    relation: ID


@router.post('/personal-projections')
def prepare_personal_projection(body: PersonalProjection, request: Request,
        key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=96)],
        identity=Depends(require_permission('profile.personal.provision'))):
    from services.user_profile.access import IdempotencyConflict
    from services.user_profile.personal_projection import provision_projection
    try:
        with request.state.profile_connect() as connection:
            return provision_projection(connection, identity, body.model_dump(), key)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Personal projection is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Personal projection request conflicts') from None
    except (ValueError, psycopg.Error):
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


class SourceInvalidation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    event_id: ID
    user: ID
    source_id: ID
    source_revision: Annotated[int, Field(ge=1, le=9223372036854775807)]
    source_epoch: Annotated[int, Field(ge=0, le=9223372036854775807)]
    action: Literal['corrected', 'forgotten', 'rewound', 'access_changed']


@router.post('/internal/source-changes')
def invalidate_source(body: SourceInvalidation, request: Request,
                      key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                      expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                      expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                      identity=Depends(require_permission('memory.invalidate'))):
    from services.user_profile.access import IdempotencyConflict
    from services.user_profile.source_notices import invalidate
    if (expected_app is None) != (expected_tenant is None):
        raise _error(400, 'invalid_request', 'Expected application and tenant must be supplied together')
    try:
        with request.state.profile_connect() as connection:
            return invalidate(connection, identity, body.model_dump(mode='json'), key,
                              None if expected_app is None else (expected_app, expected_tenant))
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Event or idempotency key conflicts') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


class ProductReaders(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['product_policy']


class AllowlistReaders(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['allowlist']
    personas: Annotated[list[ID], Field(max_length=100)]

    @model_validator(mode='after')
    def unique_personas(self):
        if len(set(self.personas)) != len(self.personas):
            raise ValueError('duplicate persona')
        return self


class Access(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    readers: Annotated[Union[ProductReaders, AllowlistReaders], Field(discriminator='mode')]
    allow_group: bool
    excluded_fields: Annotated[list[ID], Field(max_length=100)]

    @model_validator(mode='after')
    def unique_fields(self):
        if len(set(self.excluded_fields)) != len(self.excluded_fields):
            raise ValueError('duplicate field')
        return self


class ChangeAccess(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_profile_version: Annotated[int, Field(ge=0, le=9223372036854775806)]
    access: Access


@router.get('/dictionary')
def dictionary(request: Request, revision: Annotated[int | None, Query(ge=1)] = None,
               identity=Depends(require_permission('profile.dictionary'))):
    try:
        with request.state.profile_connect() as connection, connection.transaction():
            lock_current_identity(connection, identity)
            if revision is None:
                row = connection.execute('''SELECT revision,fields FROM profile_dictionary_revisions
                  WHERE app_id=%s AND is_current FOR SHARE''', (identity.app_id,)).fetchone()
            else:
                row = connection.execute('''SELECT revision,fields FROM profile_dictionary_revisions
                  WHERE app_id=%s AND revision=%s FOR SHARE''', (identity.app_id, revision)).fetchone()
            if row is None:
                raise _error(404, 'not_found', 'Dictionary revision is unavailable')
            return {'dictionary_revision': row[0], 'fields': row[1]}
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Credential is no longer authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.get('/internal/dictionary')
def scoped_dictionary(request: Request,
                      expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                      expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                      identity=Depends(require_permission('profile.dictionary'))):
    """Return the current dictionary only for the caller's verified route."""
    try:
        with request.state.profile_connect() as connection, connection.transaction():
            lock_current_identity(connection, identity)
            if identity.app_id != expected_app or expected_tenant not in identity.tenants:
                raise ContactNotAuthorized()
            row = connection.execute('''SELECT revision,fields FROM profile_dictionary_revisions
              WHERE app_id=%s AND is_current FOR SHARE''', (identity.app_id,)).fetchone()
            if row is None:
                raise _error(404, 'not_found', 'Dictionary revision is unavailable')
            return {'app_id': identity.app_id, 'tenant_id': expected_tenant,
                    'dictionary_revision': row[0], 'fields': row[1]}
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Credential is no longer authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.get('/users/{user_id}/access')
def get_user_access(user_id: ID, request: Request,
                    expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                    expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                    identity=Depends(require_permission('profile.manage'))):
    from services.user_profile.access import get_access
    try:
        with request.state.profile_connect() as connection:
            expected = _expected_subject(connection, identity, user_id, 'profile.manage', expected_app, expected_tenant)
            return get_access(connection, identity, user_id, expected)
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.put('/users/{user_id}/access')
def set_user_access(user_id: ID, body: ChangeAccess, request: Request,
                    key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                    identity=Depends(require_permission('profile.manage'))):
    from services.user_profile.access import IdempotencyConflict, VersionConflict, set_access
    try:
        with request.state.profile_connect() as connection:
            return set_access(connection, identity, user_id, body.model_dump(mode='json'), key)
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with an earlier request') from None
    except VersionConflict:
        raise _error(409, 'version_conflict', 'Profile version changed') from None
    except psycopg.Error as exc:
        # Only emit PostgreSQL's fixed-format SQLSTATE, never exception text,
        # query parameters, identifiers or profile data.
        state = exc.sqlstate
        safe_state = state if isinstance(state, str) and re.fullmatch(r'[0-9A-Z]{5}', state) else 'unknown'
        logging.getLogger(__name__).warning('Profile access update storage error (SQLSTATE %s)', safe_state)
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


from services.user_profile.claim_models import ClaimChange, SetClaim


def _expected_subject(connection, identity, user, permission, app, tenant):
    if (app is None) != (tenant is None):
        raise SubjectNotAuthorized()
    if app is None:
        return None
    from services.common.subject_scope import resolve_subject
    with connection.transaction():
        lock_current_identity(connection, identity)
        resolved = resolve_subject(connection, identity, user, permission)
        if (identity.app_id, resolved) != (app, tenant):
            raise SubjectNotAuthorized()
    return app, tenant


@router.get('/internal/users/{user_id}/delegation-version')
def delegation_version(user_id: ID, request: Request,
                       expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                       expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                       delegation: Annotated[str, Header(alias='X-Profile-Delegation')],
                       identity=Depends(require_permission('profile.write'))):
    """Pin the version used by an asynchronous, scope-bound owner intent."""
    from services.user_profile.access import lock_state
    try:
        if delegation != 'durable-v1' or 'profile.delegate' not in identity.permissions:
            raise ContactNotAuthorized()
        with request.state.profile_connect() as connection, connection.transaction():
            scope, state = lock_state(connection, identity, user_id, 'profile.write')
            if scope[:2] != (expected_app, expected_tenant):
                raise SubjectNotAuthorized()
            return {'app_id': scope[0], 'tenant_id': scope[1], 'user_id': user_id, 'profile_version': state[0]}
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.get('/internal/users/{user_id}/recovery-version')
def recovery_version(user_id: ID, request: Request,
                     since: Annotated[int, Query(ge=0, le=9223372036854775807)],
                     expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                     expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                     delegation: Annotated[str, Header(alias='X-Profile-Delegation')],
                     identity=Depends(require_permission('profile.write'))):
    """Advance only across a complete sequence of source invalidations."""
    from services.user_profile.access import lock_state
    try:
        if delegation != 'durable-v1' or 'profile.delegate' not in identity.permissions:
            raise ContactNotAuthorized()
        with request.state.profile_connect() as connection, connection.transaction():
            scope, state = lock_state(connection, identity, user_id, 'profile.write')
            if scope[:2] != (expected_app, expected_tenant):
                raise SubjectNotAuthorized()
            current = state[0]
            if since > current:
                raise _error(409, 'version_conflict', 'Profile version changed')
            count, distinct, safe = connection.execute('''SELECT count(*),count(DISTINCT profile_version),
              COALESCE(bool_and(kind='source.invalidated'),true) FROM user_profile_outbox
              WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) AND profile_version>%s AND profile_version<=%s''',
              scope+(since,current)).fetchone()
            if count != current-since or distinct != count or not safe:
                raise _error(409, 'version_conflict', 'Profile version changed')
            return {'app_id':scope[0], 'tenant_id':scope[1], 'user_id':user_id,
                    'since':since, 'profile_version':current}
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.get('/internal/users/{user_id}/source-admission-version')
def source_admission_version(user_id: ID, request: Request,
                             since: Annotated[int, Query(ge=0, le=9223372036854775807)],
                             expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                             expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                             delegation: Annotated[str, Header(alias='X-Profile-Delegation')],
                             identity=Depends(require_permission('profile.write'))):
    """Certify source admission across invalidations and autonomous extraction only."""
    from services.user_profile.access import lock_state
    try:
        if delegation != 'durable-v1' or 'profile.delegate' not in identity.permissions:
            raise ContactNotAuthorized()
        with request.state.profile_connect() as connection, connection.transaction():
            scope, state = lock_state(connection, identity, user_id, 'profile.write')
            if scope[:2] != (expected_app, expected_tenant):
                raise SubjectNotAuthorized()
            current = state[0]
            if since > current:
                raise _error(409, 'version_conflict', 'Profile version changed')
            count, distinct, safe = connection.execute('''SELECT count(*),count(DISTINCT profile_version),
              COALESCE(bool_and(kind='source.invalidated' OR extraction_only),true)
              FROM user_profile_outbox WHERE (app_id,tenant_id,user_id)=(%s,%s,%s)
                AND profile_version>%s AND profile_version<=%s''', scope+(since,current)).fetchone()
            if count != current-since or distinct != count or not safe:
                raise _error(409, 'version_conflict', 'Profile version changed')
            return {'app_id':scope[0], 'tenant_id':scope[1], 'user_id':user_id,
                    'since':since, 'profile_version':current}
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.get('/internal/users/{user_id}/extraction-proof-presence')
def extraction_proof_presence(user_id: ID, request: Request, proof: ID,
                              expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                              expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                              delegation: Annotated[str, Header(alias='X-Profile-Delegation')],
                              identity=Depends(require_permission('profile.write'))):
    """Report owner membership, not source authorization or fact contents."""
    from services.user_profile.access import lock_state
    try:
        if delegation != 'durable-v1' or 'profile.delegate' not in identity.permissions:
            raise ContactNotAuthorized()
        with request.state.profile_connect() as connection, connection.transaction():
            scope, state = lock_state(connection, identity, user_id, 'profile.write')
            if scope[:2] != (expected_app, expected_tenant):
                raise SubjectNotAuthorized()
            present = connection.execute('''SELECT EXISTS (
              SELECT 1 FROM user_profile_claims c JOIN user_profile_claim_revisions r
                ON (r.claim_id,r.revision)=(c.claim_id,c.current_revision)
              WHERE (c.app_id,c.tenant_id,c.user_id)=(%s,%s,%s)
                AND r.state IN ('active','candidate','disputed') AND r.basis->>'type'='memory'
                AND r.basis->'proofs' ? %s)''', scope+(proof,)).fetchone()[0]
            return {'app_id':scope[0], 'tenant_id':scope[1], 'user_id':user_id,
                    'profile_version':state[0], 'present':present}
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


class ExtractionFence(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    intention_key: ID


@router.post('/internal/users/{user_id}/extraction-fence')
def extraction_fence(user_id: ID, body: ExtractionFence, request: Request,
                     expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                     expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                     delegation: Annotated[str, Header(alias='X-Profile-Delegation')],
                     identity=Depends(require_permission('profile.write'))):
    from services.user_profile.extraction_fence import fence, InconsistentReceipt
    try:
        if delegation not in ('extract-v1','durable-v1') or 'profile.delegate' not in identity.permissions:
            raise ContactNotAuthorized()
        with request.state.profile_connect() as connection:
            return fence(connection,identity,user_id,body.intention_key,(expected_app,expected_tenant),delegation)
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except (InconsistentReceipt,psycopg.Error):
        raise _error(503, 'unavailable', 'Profile receipt unavailable') from None


@router.post('/users/{user_id}/claims', status_code=201)
@router.post('/internal/users/{user_id}/delegated-claims', status_code=201)
@router.post('/internal/users/{user_id}/extracted-claims', status_code=201)
def add_user_claim(user_id: ID, body: SetClaim, request: Request,
                   key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                   expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                   expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                   delegation: Annotated[str | None, Header(alias='X-Profile-Delegation')] = None,
                   identity=Depends(require_permission('profile.write'))):
    from services.user_profile.access import IdempotencyConflict, VersionConflict
    from services.user_profile.claims import InvalidValue, UnsupportedEvidence, add_claim
    from services.user_profile.commit_clock import CommitTimeUnavailable, persist_revision
    from services.user_profile.memory_admission import admit, revalidate_write
    from services.user_profile.memory_evidence_client import EvidenceUnavailable
    try:
        extracted = request.url.path.endswith('/extracted-claims')
        if (not request.url.path.startswith('/v1/internal/') and delegation is not None
                or request.url.path.startswith('/v1/internal/') and delegation is None
                or delegation is not None and (delegation != ('extract-v1' if extracted else 'durable-v1')
                or 'profile.delegate' not in identity.permissions
                or expected_app is None or expected_tenant is None)):
            raise ContactNotAuthorized()
        command = body.model_dump(mode='json', by_alias=True, exclude_none=True)
        with request.state.profile_connect() as connection:
            expected = _expected_subject(connection, identity, user_id, 'profile.write', expected_app, expected_tenant)
            admission = admit(connection, identity, user_id, command)
            result = add_claim(connection, identity, user_id, command, key, admission, expected,
                               delegation is not None, merge_extracted=extracted)
        with request.state.profile_connect() as connection:
            result['revised_at'] = persist_revision(connection, result['claim_id'], result['revision']).isoformat()
        if admission is not None:
            with request.state.profile_connect() as connection:
                revalidate_write(connection, identity, user_id, command, admission)
        return result
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except InvalidValue:
        raise _error(422, 'invalid_value', 'Field or value is not allowed by the dictionary') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with an earlier request') from None
    except VersionConflict:
        raise _error(409, 'version_conflict', 'Profile version changed') from None
    except (UnsupportedEvidence, EvidenceUnavailable, CommitTimeUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required profile dependency is unavailable') from None


@router.get('/users/{user_id}/claims')
def list_user_claims(user_id: ID, request: Request, cursor: ID | None = None,
                     limit: Annotated[int, Query(ge=1, le=100)] = 25,
                     state: Literal['active', 'candidate', 'disputed'] | None = None,
                     known_at: AwareDatetime | None = None,
                     expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                     expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                     identity=Depends(require_permission('profile.manage'))):
    from services.user_profile.claims import InvalidValue, StaleCursor, UnsupportedEvidence, list_claims
    from services.user_profile.memory_admission import admit_read, read_hash
    from services.user_profile.memory_evidence_client import EvidenceUnavailable
    try:
        with request.state.profile_connect() as connection:
            expected = _expected_subject(connection, identity, user_id, 'profile.manage', expected_app, expected_tenant)
            admission = admit_read(connection, identity, user_id)
            result = list_claims(connection, identity, user_id, cursor, limit, state, admission, expected,known_at)
            if admission.allowed:
                final = admit_read(connection, identity, user_id)
                if final.version != admission.version or read_hash(final) != read_hash(admission):
                    raise StaleCursor()
            return result
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except StaleCursor:
        raise _error(409, 'stale_context', 'Profile cursor is no longer current') from None
    except InvalidValue:
        raise _error(422, 'invalid_value', 'Knowledge time cannot be in the future') from None
    except (UnsupportedEvidence, EvidenceUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None


@router.post('/users/{user_id}/claims/{claim_id}/changes')
@router.post('/internal/users/{user_id}/delegated-claims/{claim_id}/changes')
def change_user_claim(user_id: ID, claim_id: ID, body: ClaimChange, request: Request,
                      key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                      expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                      expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                      delegation: Annotated[str | None, Header(alias='X-Profile-Delegation')] = None,
                      identity=Depends(require_permission('profile.manage'))):
    from services.user_profile.access import IdempotencyConflict, VersionConflict
    from services.user_profile.claims import ClaimNotFound, InvalidValue, UnsupportedEvidence, change_claim
    from services.user_profile.commit_clock import CommitTimeUnavailable, persist_revision
    from services.user_profile.memory_admission import admit, revalidate_write
    from services.user_profile.memory_evidence_client import EvidenceUnavailable
    try:
        if (not request.url.path.startswith('/v1/internal/') and delegation is not None
                or request.url.path.startswith('/v1/internal/') and delegation is None
                or delegation is not None and (delegation != 'durable-v1' or 'profile.delegate' not in identity.permissions
                or expected_app is None or expected_tenant is None)):
            raise ContactNotAuthorized()
        command = body.model_dump(mode='json', by_alias=True, exclude_none=True)
        with request.state.profile_connect() as connection:
            expected = _expected_subject(connection, identity, user_id, 'profile.manage', expected_app, expected_tenant)
            admission = (admit(connection, identity, user_id, command, 'profile.manage')
                         if command['action'] == 'replace' else None)
            if command['action'] == 'confirm' and delegation is None:
                from services.user_profile.confirmation_coordinator import confirm
                result = confirm(request.state.profile_connect, identity, user_id, claim_id, command, key, expected)
            else:
                result = change_claim(connection, identity, user_id, claim_id, command, key, admission, expected,
                                      delegation is not None)
        with request.state.profile_connect() as connection:
            result['revised_at'] = persist_revision(connection, result['claim_id'], result['revision']).isoformat()
        if command['action'] == 'replace' and admission is not None:
            with request.state.profile_connect() as connection:
                revalidate_write(connection, identity, user_id, command, admission, 'profile.manage')
        return result
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except ClaimNotFound:
        raise _error(404, 'not_found', 'Claim is unavailable') from None
    except InvalidValue:
        raise _error(422, 'invalid_value', 'Claim change is not allowed') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with an earlier request') from None
    except VersionConflict:
        raise _error(409, 'version_conflict', 'Profile version or revision changed') from None
    except (UnsupportedEvidence, EvidenceUnavailable, CommitTimeUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required profile dependency is unavailable') from None


class Erase(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_profile_version: Annotated[int, Field(ge=0, le=9223372036854775806)]


@router.post('/users/{user_id}/erasure')
def erase_user_profile(user_id: ID, body: Erase, request: Request,
                       key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                       identity=Depends(require_permission('profile.erase'))):
    from services.user_profile.access import IdempotencyConflict, VersionConflict
    from services.user_profile.erase import erase_profile
    try:
        with request.state.profile_connect() as connection:
            return erase_profile(connection, identity, user_id, body.model_dump(), key)
    except (ContactNotAuthorized, SubjectNotAuthorized):
        raise _error(403, 'forbidden', 'Subject is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with an earlier request') from None
    except VersionConflict:
        raise _error(409, 'version_conflict', 'Profile version changed') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None

from services.user_profile.projection_models import ViewRequest


@router.post('/users/{user_id}/views')
def view_user_profile(user_id: ID, body: ViewRequest, request: Request,
                      expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                      expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                      identity=Depends(require_permission('profile.project'))):
    from services.user_profile.projection import InvalidProjectionTime, ProjectionDenied, StaleProjection, project
    from services.user_profile.claims import UnsupportedEvidence
    from services.user_profile.memory_admission import admit_read, read_hash
    from services.user_profile.memory_evidence_client import EvidenceUnavailable
    from services.user_profile.commit_clock import CommitTimeUnavailable
    try:
        if ((expected_app is None) != (expected_tenant is None)
                or expected_app is not None and (expected_app != identity.app_id or expected_tenant != body.scope.tenant)):
            raise ProjectionDenied()
        # admit_read and project each own their transaction. In particular,
        # keep the evidence round trips outside any profile transaction.
        gate = getattr(request.state, 'profile_view_gate', None)
        with (nullcontext(gate) if gate is not None else request.state.profile_connect()) as connection:
            admission = admit_read(connection, identity, user_id, body.scope, body)
            result = project(connection, identity, user_id, body, admission)
            if admission.allowed:
                final = admit_read(connection, identity, user_id, body.scope, body)
                if final.version != admission.version or read_hash(final) != read_hash(admission):
                    raise StaleProjection()
                if gate is not None:
                    # The final evidence check can cross a network boundary.
                    # Fail closed if the session holding our gate disappeared.
                    with connection.transaction():
                        connection.execute("SELECT 1")
            return result
    except (ContactNotAuthorized, SubjectNotAuthorized, ProjectionDenied):
        raise _error(403, 'forbidden', 'Projection recipient is not authorized') from None
    except InvalidProjectionTime:
        raise _error(422, 'invalid_value', 'Projection time is invalid') from None
    except StaleProjection:
        raise _error(409, 'stale_context', 'Profile snapshot is no longer current') from None
    except (UnsupportedEvidence, EvidenceUnavailable, CommitTimeUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Profile storage unavailable') from None
