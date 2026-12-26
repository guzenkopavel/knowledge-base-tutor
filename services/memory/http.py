"""Memory HTTP contract, implemented incrementally under the SDD plan."""
import os
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator
import psycopg

from services.common.http_auth import _error, require_permission
from services.memory.event_models import ServiceRef
from services.memory.recall_models import DescribedPeriod
from services.memory.scope import ContactNotAuthorized
from services.memory.sessions import (ConfigurationUnavailable, IdempotencyConflict,
                                      SessionConflict, open_session)

ID = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')]


class Selector(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user: ID
    persona: ID
    channel: ID
    audience: Literal['private', 'group']
    scene: ID | None = None
    branch: ID = 'main'

    @model_validator(mode='after')
    def scene_is_not_explicit_null(self):
        if 'scene' in self.model_fields_set and self.scene is None:
            raise ValueError('scene must be omitted or be an ID')
        return self


class Open(BaseModel):
    model_config = ConfigDict(extra='forbid')
    client_session: ID
    select: Selector


class PersonalContact(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tenant: ID
    user: ID
    persona: ID
    relation: ID


router = APIRouter(prefix='/v1')


class ClaimPlanFollowup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['claim']
    turn_id: ID


class ChangePlanFollowup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['issue', 'release', 'confirm']
    turn_id: ID
    attempt_id: ID


class ReplyToPlanFollowup(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['reply']
    turn_id: ID
    attempt_id: ID
    reply: ServiceRef


class PlanOutcomePeriod(BaseModel):
    model_config = ConfigDict(extra='forbid')
    event_from: AwareDatetime | None = None
    event_before: AwareDatetime | None = None

    @model_validator(mode='after')
    def ordered_period(self):
        if self.event_from and self.event_before and self.event_from >= self.event_before:
            raise ValueError('Outcome period must increase')
        return self


class ReadPlanOutcome(PlanOutcomePeriod):
    op: Literal['outcome']
    turn_id: ID


class ReadPrivatePlanOutcome(PlanOutcomePeriod):
    min_version: Annotated[int, Field(strict=True, ge=0, le=2147483647)] = 0


@router.post('/sessions/{session_id}/plan-outcome')
def plan_outcome_http(session_id: ID, request: Request, body: ReadPrivatePlanOutcome,
                      identity=Depends(require_permission('memory.search'))):
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.plan_followups import read_plan_outcome
    from services.memory.read_records import MinimumVersionUnavailable
    try:
        with request.app.state.memory_connect() as connection:
            return read_plan_outcome(connection, identity, session_id, body.model_dump())
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Plan history is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except (StaleContext, MinimumVersionUnavailable):
        raise _error(409, 'stale_context', 'Plan history is no longer current') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


class ReadStory(BaseModel):
    model_config = ConfigDict(extra='forbid')
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)] | None = None
    story_id: ID | None = None
    scheduled: DescribedPeriod | None = None
    turn_id: ID | None = None
    min_version: Annotated[int, Field(strict=True, ge=0, le=2147483647)] = 0

    @model_validator(mode='after')
    def one_lookup(self):
        if sum(item is not None for item in (self.topic, self.story_id, self.scheduled)) != 1:
            raise ValueError('Specify one story selector')
        if self.scheduled and (self.scheduled.before - self.scheduled.start).total_seconds() > 25 * 3600:
            raise ValueError('Expected a single local day')
        return self


@router.post('/sessions/{session_id}/story-read')
def story_read_http(session_id: ID, request: Request, body: ReadStory,
                    identity=Depends(require_permission('memory.search'))):
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.story_read import read_story
    try:
        with request.app.state.memory_connect() as connection:
            return read_story(connection, identity, session_id, body.model_dump())
    except (ContactNotAuthorized, MemoryDisabled):
        raise _error(403, 'forbidden', 'Story history is not authorized') from None
    except (StaleContext, MinimumVersionUnavailable):
        raise _error(409, 'stale_context', 'Story history is no longer current') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


class ClaimStoryQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['claim']
    turn_id: ID
    topic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


class ChangeStoryQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['issue', 'release']
    turn_id: ID
    attempt_id: ID


class ConfirmStoryQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['confirm']
    turn_id: ID
    attempt_id: ID
    question: ServiceRef
    delivery: ServiceRef
    start: Annotated[int, Field(ge=0, le=500)]
    end: Annotated[int, Field(gt=0, le=500)]


class ReplyToStoryQuestion(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    attempt_id: ID
    reply: ServiceRef


def _story_write(request, identity, session_id, body, operation):
    from services.memory.events import MemoryDisabled, StaleContext
    try:
        with request.app.state.memory_connect() as connection:
            return operation(connection, identity, session_id, body.model_dump())
    except (ContactNotAuthorized, MemoryDisabled):
        raise _error(403, 'forbidden', 'Story operation is not authorized') from None
    except (IdempotencyConflict, StaleContext):
        raise _error(409, 'stale_context', 'Story evidence is no longer current') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/sessions/{session_id}/story-question')
def story_question_http(session_id: ID, request: Request,
                        body: ClaimStoryQuestion | ChangeStoryQuestion | ConfirmStoryQuestion,
                        identity=Depends(require_permission('memory.plan_followup'))):
    from services.memory.story_questions import story_question
    return _story_write(request, identity, session_id, body, story_question)


@router.post('/sessions/{session_id}/story-reply')
def story_reply_http(session_id: ID, request: Request, body: ReplyToStoryQuestion,
                     identity=Depends(require_permission('event.write'))):
    from services.memory.story_questions import story_reply
    return _story_write(request, identity, session_id, body, story_reply)


@router.post('/sessions/{session_id}/plan-followup')
def plan_followup_http(session_id: ID, request: Request,
                       body: ClaimPlanFollowup | ChangePlanFollowup | ReplyToPlanFollowup | ReadPlanOutcome,
                       identity=Depends(require_permission('memory.plan_followup'))):
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.plan_followups import plan_followup
    try:
        with request.app.state.memory_connect() as connection:
            return plan_followup(connection, identity, session_id, body.model_dump())
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Plan follow-up is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Plan is no longer current') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


from services.memory.evidence_models import EvidenceIngestRequest, EvidenceRequest
from services.memory.gateway_models import GatewayRequest


@router.post('/gateway/chat/completions')
def gateway_chat(body: dict, request: Request,
                 session_id: Annotated[ID, Header(alias='X-Memory-Session')],
                 key: Annotated[ID, Header(alias='Idempotency-Key')],
                 identity=Depends(require_permission('model.proxy'))):
    from fastapi.responses import JSONResponse, StreamingResponse
    from services.memory.events import EventConflict, InvalidEvent, MemoryDisabled, OpenTurn, StaleContext
    from services.memory.commit_clock import CommitTimeUnavailable, persist_source_commit_time
    from services.memory.gateway_capture import (advance_packet, assert_packet_advance_safe, capture_inputs,
        capture_output, preflight_output_revision, revalidate_inputs, revalidate_output)
    from services.memory.profile_projection_client import ProfileUnavailable, _packet
    from services.memory.context import ContextUnavailable
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.working_state import BudgetTooSmall, WorkingStateUnavailable
    from pydantic import ValidationError
    from services.memory.gateway_transit import (AttemptUnknown, GatewayUnavailable, UpstreamError,
        begin, cancellable_stream, check, existing, finish, finish_authorized, invoke, open_stream, route, stream)
    try:
        body = GatewayRequest.model_validate(body)
    except ValidationError:
        raise _error(400, 'unsupported_format', 'Unsupported gateway request format') from None
    memory = body.memory
    request_id = None
    defer_output = False
    try:
        profile_baseline = None
        if memory is not None and memory.capture != 'off' and any(
                message.role == 'user' for _, message in body.captured_inputs()):
            from services.memory.profile_source_baseline import before_event
            with request.app.state.memory_connect() as baseline_connection:
                profile_baseline = before_event(baseline_connection, identity, session_id,
                    {'meta': {'role': 'user'}, 'data': {'kind': 'message', 'stage': 'final_input'}})
        with request.app.state.memory_connect() as connection:
            scope = existing(connection, identity, session_id, key, body)
            check(connection, identity, session_id, scope, memory)
            routing = route(identity.app_id, scope[0], body.model)
            url, token, model, injection_allowed, max_output_tokens, disable_reasoning = routing
            if memory is not None and memory.inject == 'gateway' and not injection_allowed:
                raise GatewayUnavailable()
            with connection.transaction():
                if memory is not None and memory.client_packet_id and memory.capture != 'off':
                    _packet(connection, identity, session_id, memory.client_packet_id)
                request_id, scope = begin(connection, identity, session_id, key, body)
                receipts = capture_inputs(connection, identity, session_id, body, request_id,
                                          profile_baseline=profile_baseline)
                # A replayed input can be byte-identical yet refer to an older
                # revision. Reject the entire batch before committing any new
                # sources or advancing the packet, not after the transaction.
                revalidate_inputs(connection, identity, session_id, body, receipts)
                if memory is not None and memory.client_packet_id and memory.capture != 'off':
                    assert_packet_advance_safe(connection, memory.client_packet_id, receipts)
                    memory = memory.model_copy(update={'client_packet_id':advance_packet(connection, memory.client_packet_id)})
                if body.capture_output():
                    defer_output = preflight_output_revision(connection, identity, session_id, body, request_id,
                                                             memory.client_packet_id)
            if receipts:
                with connection.transaction():
                    for receipt in receipts:
                        persist_source_commit_time(connection, receipt['source']['id'], receipt['source']['rev'])
            messages = None
            if memory is not None and memory.inject == 'gateway':
                from services.memory.gateway_injection import prepare, upstream_messages
                packet = prepare(connection, identity, session_id, body)
                memory = memory.model_copy(update={'client_packet_id':packet['packet_id']})
                messages = upstream_messages(body, packet)
                if body.capture_output():
                    # This packet did not exist during the initial capture.
                    # Check the proposed output against it before the provider
                    # can return bytes, under the packet's version lock.
                    with connection.transaction():
                        _packet(connection, identity, session_id, memory.client_packet_id)
                        defer_output = (preflight_output_revision(connection, identity, session_id, body,
                                         request_id, memory.client_packet_id) or defer_output)
            check(connection, identity, session_id, scope, memory)
            revalidate_inputs(connection, identity, session_id, body, receipts)
            if route(identity.app_id, scope[0], body.model) != routing:
                raise GatewayUnavailable()
            if body.stream:
                upstream = open_stream(url, token, model, body, messages, max_output_tokens, disable_reasoning)
                iterator = stream(upstream, request.app.state.memory_connect, identity,
                    session_id, scope, memory, request_id, routing, body.model, body, receipts, defer_output)
                return StreamingResponse(cancellable_stream(iterator, upstream,
                    request.app.state.memory_connect, request_id),
                    media_type='text/event-stream', headers={'X-Memory-Request-Id': request_id,
                    'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})
            result = invoke(url, token, model, body, messages, max_output_tokens, disable_reasoning)
            if route(identity.app_id, scope[0], body.model) != routing:
                raise GatewayUnavailable()
            revalidate_inputs(connection, identity, session_id, body, receipts)
            captured = None
            if body.capture_output():
                check(connection, identity, session_id, scope, memory)
                with connection.transaction():
                    if memory.client_packet_id:
                        _packet(connection, identity, session_id, memory.client_packet_id)
                    captured = capture_output(connection, identity, session_id, body, request_id,
                                              result['choices'][0]['message']['content'])
                    if memory.client_packet_id:
                        assert_packet_advance_safe(connection, memory.client_packet_id, [captured])
                        memory = memory.model_copy(update={'client_packet_id':advance_packet(connection, memory.client_packet_id)})
            if captured:
                with connection.transaction():
                    persist_source_commit_time(connection, captured['source']['id'], captured['source']['rev'])
            if route(identity.app_id, scope[0], body.model) != routing:
                raise GatewayUnavailable()
            revalidate_inputs(connection, identity, session_id, body, receipts)
            revalidate_output(connection, identity, session_id, body, captured)
            finish_authorized(connection, identity, session_id, scope, memory, request_id)
        return JSONResponse(result, headers={'X-Memory-Request-Id': request_id})
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session or credential is no longer authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Gateway authority is no longer current') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except (EventConflict, psycopg.errors.UniqueViolation):
        raise _error(409, 'version_conflict', 'Event or source revision conflicts with existing state') from None
    except OpenTurn:
        raise _error(409, 'open_turn', 'Tool calls in this turn are still open') from None
    except InvalidEvent:
        raise _error(422, 'invalid_event', 'Event does not match the conversation state') from None
    except BudgetTooSmall as exc:
        error = _error(422, 'budget_too_small', 'Required context does not fit')
        error.detail['min_tokens'] = exc.minimum
        raise error from None
    except AttemptUnknown:
        raise _error(409, 'attempt_unknown', 'Generation was already attempted') from None
    except GatewayUnavailable:
        raise _error(503, 'unavailable', 'Gateway configuration is unavailable') from None
    except UpstreamError:
        if request_id is not None:
            try:
                with request.app.state.memory_connect() as connection:
                    finish(connection, request_id, 'failed')
            except psycopg.Error:
                pass
        raise _error(502, 'upstream_error', 'Model provider request failed') from None
    except (ProfileUnavailable, ContextUnavailable, MinimumVersionUnavailable, WorkingStateUnavailable,
            CommitTimeUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/internal/evidence/check')
def check_profile_evidence_http(body: EvidenceRequest, request: Request,
                                expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                                expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                                identity=Depends(require_permission('profile.evidence'))):
    from services.memory.profile_evidence import check
    try:
        if (expected_app is None) != (expected_tenant is None):
            raise ContactNotAuthorized()
        payload = body.model_dump(mode='python')
        payload['fact'] = body.fact.model_dump(mode='json', by_alias=True, exclude_none=True)
        payload['qualifier'] = body.qualifier.model_dump(mode='json', exclude_none=True)
        connect = getattr(request.app.state, 'evidence_connect', request.app.state.memory_connect)
        with connect() as connection:
            return check(connection, identity, payload,
                         (expected_app, expected_tenant) if expected_app is not None else None)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Subject or credential is not authorized') from None
    except ValueError:
        raise _error(422, 'invalid_request', 'Invalid evidence time') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/internal/evidence/check-ingest')
@router.post('/internal/evidence/check-origin')
def check_profile_ingest_http(body: EvidenceIngestRequest, request: Request,
                              expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                              expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                              identity=Depends(require_permission('profile.evidence'))):
    from services.memory.profile_evidence import check_ingest
    payload = body.model_dump(mode='python')
    payload['fact'] = body.fact.model_dump(mode='json', by_alias=True, exclude_none=True)
    payload['qualifier'] = body.qualifier.model_dump(mode='json', exclude_none=True)
    try:
        with request.app.state.memory_connect() as connection:
            purpose = 'read' if request.url.path.endswith('/check-origin') else 'ingest'
            return check_ingest(connection, identity, payload, expected_app, expected_tenant, purpose)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Application or tenant is not authorized') from None
    except ValueError:
        raise _error(422, 'invalid_request', 'Invalid evidence time') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


from services.memory.evidence_models import ConfirmationDecision, ConfirmationRequest


@router.post('/internal/evidence/confirm')
def confirm_profile_evidence_http(body: ConfirmationRequest, request: Request,
                                  expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                                  expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                                  identity=Depends(require_permission('profile.evidence'))):
    from services.memory.profile_confirmation import ConfirmationConflict, confirm
    payload = body.model_dump(mode='json', by_alias=True, exclude_none=True)
    try:
        with request.app.state.memory_connect() as connection:
            return confirm(connection, identity, expected_app, expected_tenant, payload)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Application or tenant is not authorized') from None
    except ConfirmationConflict:
        raise _error(409, 'idempotency_conflict', 'Confirmation intent conflicts') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/internal/evidence/prepare-confirmation')
def prepare_profile_confirmation_http(body: ConfirmationRequest, request: Request,
                                      expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                                      expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                                      identity=Depends(require_permission('profile.confirm_evidence'))):
    from services.memory.profile_confirmation import ConfirmationConflict
    from services.memory.profile_prepared_confirmation import prepare
    try:
        with request.app.state.memory_connect() as connection:
            connection.autocommit = True
            state = prepare(connection, identity, expected_app, expected_tenant,
                            body.model_dump(mode='json', by_alias=True, exclude_none=True))
            return {'state': state}
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Application or tenant is not authorized') from None
    except ConfirmationConflict:
        raise _error(409, 'idempotency_conflict', 'Confirmation intent conflicts') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/internal/evidence/resolve-confirmation')
def resolve_profile_confirmation_http(body: ConfirmationDecision, request: Request,
                                      expected_app: Annotated[ID, Header(alias='X-Expected-App')],
                                      expected_tenant: Annotated[ID, Header(alias='X-Expected-Tenant')],
                                      identity=Depends(require_permission('profile.confirm_evidence'))):
    from services.memory.profile_confirmation import ConfirmationConflict
    from services.memory.profile_prepared_confirmation import finish_digest
    try:
        with request.app.state.memory_connect() as connection, request.app.state.memory_connect() as guard:
            connection.autocommit = True
            state = finish_digest(connection, identity, expected_app, expected_tenant, body.user,
                                  body.intent_id, bytes.fromhex(body.request_hash), body.decision,
                                  guard_connection=guard)
            return {'state': state}
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Application or tenant is not authorized') from None
    except ConfirmationConflict:
        raise _error(409, 'idempotency_conflict', 'Confirmation intent conflicts') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


class ProfileNotice(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    event_id: ID
    user: ID
    profile_version: Annotated[int, Field(ge=0, le=9223372036854775807)]


@router.post('/internal/profile-changes')
def invalidate_profile_http(body: ProfileNotice, request: Request,
                            key: Annotated[str, Header(alias='Idempotency-Key', min_length=1, max_length=128)],
                            expected_app: Annotated[ID | None, Header(alias='X-Expected-App')] = None,
                            expected_tenant: Annotated[ID | None, Header(alias='X-Expected-Tenant')] = None,
                            identity=Depends(require_permission('profile.invalidate'))):
    from services.memory.profile_notices import NoticeConflict, invalidate
    try:
        if (expected_app is None) != (expected_tenant is None):
            raise ContactNotAuthorized()
        with request.app.state.memory_connect() as connection:
            expected=(expected_app,expected_tenant) if expected_app is not None else None
            return invalidate(connection,identity,body.model_dump(),key,expected)
    except ContactNotAuthorized:
        raise _error(403,'forbidden','Subject or credential is not authorized') from None
    except IdempotencyConflict:
        raise _error(409,'idempotency_conflict','Idempotency key conflicts with an earlier notice') from None
    except NoticeConflict:
        raise _error(409,'version_conflict','Notice conflicts with an earlier event or version') from None
    except psycopg.Error:
        raise _error(503,'unavailable','Memory storage unavailable') from None


@router.post('/personal-contacts')
def personal_contact_http(body: PersonalContact, request: Request,
                          key: Annotated[ID, Header(alias='Idempotency-Key')],
                          identity=Depends(require_permission('memory.contact.provision'))):
    from services.memory.personal_contact import provision_contact
    try:
        with request.app.state.memory_connect() as connection:
            return provision_contact(connection, identity, body.model_dump(), key)
    except (ContactNotAuthorized, ValueError):
        raise _error(403, 'forbidden', 'Personal contact is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.post('/sessions')
def open_session_http(body: Open, request: Request,
                      key: Annotated[str, Header(alias='Idempotency-Key',
                                                pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')],
                      identity=Depends(require_permission('session.open'))):
    try:
        with request.app.state.memory_connect() as connection:
            return open_session(connection, identity, body.model_dump(exclude_none=True), key)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Contact or scope is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except SessionConflict:
        raise _error(409, 'version_conflict', 'Client session is already bound to a different scope') from None
    except ConfigurationUnavailable:
        raise _error(503, 'unavailable', 'Application memory policy is unavailable') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


from services.memory.event_models import Append, ServiceRef


@router.post('/sessions/{session_id}/events')
def append_event_http(session_id: ID, body: Append, request: Request,
                      key: Annotated[str, Header(alias='Idempotency-Key',
                                                pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')],
                      identity=Depends(require_permission('event.write'))):
    from services.memory.commit_clock import CommitTimeUnavailable, persist_source_commit_time
    from services.memory.events import (EventConflict, InvalidEvent, MemoryDisabled, OpenTurn,
                                        StaleContext, append_event)
    from services.memory.profile_source_baseline import before_event
    try:
        payload = body.model_dump(mode='json', by_alias=True, exclude_none=True)
        with request.app.state.memory_connect() as connection:
            baseline = before_event(connection, identity, session_id, payload['event'])
        with request.app.state.memory_connect() as connection:
            receipt, changed = append_event(connection, identity, session_id, payload, key,
                                            profile_baseline=baseline, with_change=True)
        with request.app.state.memory_connect() as connection:
            persist_source_commit_time(connection, receipt['source']['id'], receipt['source']['rev'])
        from services.memory.engine_wakeup import after_append
        if changed:
            after_append(getattr(request.app.state, 'memory_wakeup', None), receipt)
        return receipt
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session or speaker is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory accumulation is disabled') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Write authority or source is no longer current') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except (EventConflict, psycopg.errors.UniqueViolation):
        raise _error(409, 'version_conflict', 'Event or source revision conflicts with existing state') from None
    except OpenTurn:
        raise _error(409, 'open_turn', 'Tool calls in this turn are still open') from None
    except InvalidEvent:
        raise _error(422, 'invalid_event', 'Event does not match the current conversation state') from None
    except (psycopg.Error, CommitTimeUnavailable):
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


class EventRevocation(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    source_ids: Annotated[list[ID], Field(min_length=1, max_length=32)]

    @model_validator(mode='after')
    def distinct_ids(self):
        if len(set(self.source_ids)) != len(self.source_ids):
            raise ValueError('Duplicate source')
        return self


@router.post('/sessions/{session_id}/event-revocations')
def revoke_events_http(session_id: ID, body: EventRevocation, request: Request,
                       key: Annotated[ID, Header(alias='Idempotency-Key')],
                       identity=Depends(require_permission('owner.manage'))):
    from services.memory.forget import revoke_events
    try:
        with request.app.state.memory_connect() as connection:
            return revoke_events(connection, identity, session_id, body.source_ids, key)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


class SetPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['set_policy']
    if_version: Annotated[int, Field(ge=0, le=2147483647)]
    policy_ref: ID


class SourceTarget(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source: ServiceRef


class RecordTarget(BaseModel):
    model_config = ConfigDict(extra='forbid')
    record_id: ID


class Forget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['forget']
    if_version: Annotated[int, Field(ge=0, le=2147483647)]
    target: SourceTarget | RecordTarget
    area: Literal['profile', 'relation', 'scene']


class SetMention(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['set_mention']
    if_version: Annotated[int, Field(ge=0, le=2147483647)]
    record_id: ID
    initiative: Literal['allow', 'deny']
    area: Literal['profile', 'relation', 'scene']


class Rewind(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    op: Literal['rewind']
    if_version: Annotated[int, Field(ge=0, le=2147483647)]
    keep_through_seq: Annotated[int, Field(ge=0, le=2147483647)]


def _profile_control(request, identity, session_id, command, key):
    from services.memory.commit_clock import CommitTimeUnavailable
    from services.memory.profile_delegation import control, write
    from services.memory.profile_mutation_client import MutationConflict, MutationRejected, MutationUnavailable
    from services.memory.profile_projection_client import ProfileUnavailable
    from services.memory.events import EventConflict, MemoryDisabled, StaleContext
    from services.memory.policies import VersionConflict
    from services.memory.records import BasisNotAllowed, RecordNotFound
    from services.memory.forget import SourceNotFound
    try:
        with request.app.state.memory_connect() as connection:
            return (write if command['op'] in ('remember','revise') else control)(connection,identity,session_id,command,key)
    except (ContactNotAuthorized, BasisNotAllowed, MutationRejected, MemoryDisabled):
        raise _error(403, 'forbidden', 'Profile operation is not authorized') from None
    except (RecordNotFound, SourceNotFound):
        raise _error(404, 'not_found', 'Profile record is unavailable') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except (VersionConflict, MutationConflict, StaleContext, EventConflict):
        raise _error(409, 'version_conflict', 'Profile or memory version changed') from None
    except (MutationUnavailable, ProfileUnavailable, CommitTimeUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Profile owner is unavailable') from None


@router.post('/sessions/{session_id}/commands')
def command_http(session_id: ID, body: dict, request: Request,
                 key: Annotated[str, Header(alias='Idempotency-Key',
                                           pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')],
                 identity=Depends(require_permission(None))):
    from pydantic import ValidationError
    from services.memory.policies import PolicyNotAllowed, VersionConflict, set_policy
    permissions = {'set_policy': {'product.policy'}, 'remember': {'memory.write_explicit'},
                   'revise': {'memory.write_explicit', 'owner.manage'}, 'forget': {'owner.manage'},
                   'set_mention': {'owner.manage'}, 'rewind': {'owner.manage'}}
    operation = body.get('op')
    required = permissions.get(operation) if isinstance(operation, str) else None
    if required is None:
        raise _error(400, 'invalid_request', 'Unknown command')
    if not required.issubset(identity.permissions):
        raise _error(403, 'forbidden', 'Permission denied')
    if operation == 'rewind':
        from services.memory.events import InvalidEvent, OpenTurn, StaleContext
        from services.memory.rewind import rewind
        try:
            command = Rewind.model_validate(body)
        except ValidationError:
            raise _error(400, 'invalid_request', 'Invalid rewind command') from None
        try:
            with request.app.state.memory_connect() as connection:
                return rewind(connection, identity, session_id, command.model_dump(), key)
        except ContactNotAuthorized:
            raise _error(403, 'forbidden', 'Session scope is not authorized') from None
        except InvalidEvent:
            raise _error(422, 'invalid_event', 'Rewind boundary is outside the session') from None
        except OpenTurn:
            raise _error(409, 'open_turn', 'Rewind boundary splits an open tool call') from None
        except StaleContext:
            raise _error(409, 'stale_context', 'Rewind receipt is no longer current') from None
        except IdempotencyConflict:
            raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
        except VersionConflict as exc:
            error = _error(409, 'version_conflict', 'Memory version changed')
            error.detail['current_version'] = exc.current
            raise error from None
        except psycopg.Error:
            raise _error(503, 'unavailable', 'Memory storage unavailable') from None
    if operation == 'set_mention':
        from services.memory.commit_clock import CommitTimeUnavailable, persist_record_commit_time
        from services.memory.events import MemoryDisabled
        from services.memory.mention import set_mention
        from services.memory.records import BasisNotAllowed, RecordNotFound
        try:
            command = SetMention.model_validate(body)
        except ValidationError:
            raise _error(400, 'invalid_request', 'Invalid initiative command') from None
        if command.area == 'profile':
            return _profile_control(request,identity,session_id,command.model_dump(),key)
        try:
            with request.app.state.memory_connect() as connection:
                receipt = set_mention(connection, identity, session_id, command.model_dump(), key)
            with request.app.state.memory_connect() as connection:
                receipt['revised_at'] = persist_record_commit_time(
                    connection, receipt['record_id'], receipt['record_rev']).isoformat()
            return receipt
        except (ContactNotAuthorized, BasisNotAllowed):
            raise _error(403, 'forbidden', 'Record or source is not authorized') from None
        except RecordNotFound:
            raise _error(404, 'not_found', 'Record is unavailable') from None
        except MemoryDisabled:
            raise _error(403, 'memory_disabled', 'Memory accumulation is disabled') from None
        except IdempotencyConflict:
            raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
        except VersionConflict as exc:
            error = _error(409, 'version_conflict', 'Memory version changed')
            error.detail['current_version'] = exc.current
            raise error from None
        except (psycopg.Error, CommitTimeUnavailable):
            raise _error(503, 'unavailable', 'Memory storage unavailable') from None
    if operation in ('remember', 'revise'):
        from services.memory.events import EventConflict, MemoryDisabled, StaleContext
        from services.memory.commit_clock import CommitTimeUnavailable, persist_record_commit_time
        from services.memory.fact_models import Remember, Revise
        from services.memory.records import AmbiguousCondition, BasisNotAllowed, RecordNotFound, write_record
        try:
            command = (Remember if operation == 'remember' else Revise).model_validate(body)
        except ValidationError:
            raise _error(400, 'invalid_request', 'Invalid fact command') from None
        if command.area == 'profile':
            return _profile_control(request,identity,session_id,
                                    command.model_dump(mode='json',by_alias=True,exclude_none=True),key)
        fact = command.fact
        if fact.kind == 'reminder_request':
            from services.memory.occurrence_time import AmbiguousReminderTime, reminder_time
            try:
                reminder_time(fact.model_dump(mode='json', exclude_none=True))
            except AmbiguousReminderTime:
                raise _error(422, 'time_ambiguous', 'Reminder requires an exact time and delivery window') from None
            if fact.outcome not in {'planned', 'moved', 'cancelled'}:
                raise _error(422, 'time_ambiguous', 'Reminder requires an exact time and delivery window')
        if fact.kind == 'fiction' and command.area != 'scene':
            raise _error(403, 'forbidden', 'Fiction is restricted to its scene')
        try:
            payload = command.model_dump(mode='json', by_alias=True, exclude_none=True)
            baseline = None
            if 'inline' in payload['basis']:
                from services.memory.profile_source_baseline import before_event
                with request.app.state.memory_connect() as baseline_connection:
                    baseline = before_event(baseline_connection, identity, session_id,
                        {'meta': {'role': 'user'}, 'data': {'kind': 'message', 'stage': 'final_input'}})
            with request.app.state.memory_connect() as connection:
                receipt = write_record(connection, identity, session_id, payload, key, profile_baseline=baseline)
            # Publication time is available only after the write commits.  A
            # retry derives the same time from the same immutable revision.
            with request.app.state.memory_connect() as connection:
                receipt['revised_at'] = persist_record_commit_time(
                    connection, receipt['record_id'], receipt['record_rev']).isoformat()
            return receipt
        except ContactNotAuthorized:
            raise _error(403, 'forbidden', 'Session or speaker is not authorized') from None
        except BasisNotAllowed:
            raise _error(403, 'forbidden', 'Source is unavailable or outside the authorized area') from None
        except AmbiguousCondition:
            raise _error(422, 'time_ambiguous', 'Condition does not identify exactly one explicit event') from None
        except RecordNotFound:
            raise _error(404, 'not_found', 'Record is unavailable') from None
        except MemoryDisabled:
            raise _error(403, 'memory_disabled', 'Memory accumulation is disabled') from None
        except StaleContext:
            raise _error(409, 'stale_context', 'Write authority or source is no longer current') from None
        except IdempotencyConflict:
            raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
        except VersionConflict as exc:
            error = _error(409, 'version_conflict', 'Memory version changed')
            error.detail['current_version'] = exc.current
            raise error from None
        except (EventConflict, psycopg.errors.UniqueViolation):
            raise _error(409, 'version_conflict', 'Source revision conflicts with existing state') from None
        except (psycopg.Error, CommitTimeUnavailable):
            raise _error(503, 'unavailable', 'Memory storage unavailable') from None
    if operation == 'forget':
        from services.memory.forget import SourceNotFound, forget_record, forget_source
        try:
            command = Forget.model_validate(body)
        except ValidationError:
            raise _error(400, 'invalid_request', 'Invalid forget command') from None
        if command.area == 'profile':
            return _profile_control(request,identity,session_id,command.model_dump(),key)
        try:
            with request.app.state.memory_connect() as connection:
                handler = forget_record if isinstance(command.target, RecordTarget) else forget_source
                return handler(connection, identity, session_id, command.model_dump(), key)
        except ContactNotAuthorized:
            raise _error(403, 'forbidden', 'Session scope is not authorized') from None
        except SourceNotFound:
            raise _error(404, 'not_found', 'Source is unavailable') from None
        except IdempotencyConflict:
            raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
        except VersionConflict as exc:
            error = _error(409, 'version_conflict', 'Memory version changed')
            error.detail['current_version'] = exc.current
            raise error from None
        except psycopg.Error:
            raise _error(503, 'unavailable', 'Memory storage unavailable') from None
    if operation != 'set_policy':
        raise _error(503, 'unavailable', 'Command is not available')
    try:
        command = SetPolicy.model_validate(body)
    except ValidationError:
        raise _error(400, 'invalid_request', 'Invalid policy command') from None
    try:
        with request.app.state.memory_connect() as connection:
            return set_policy(connection, identity, session_id, command.model_dump(), key)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except PolicyNotAllowed:
        raise _error(403, 'forbidden', 'Policy is not registered for this application') from None
    except IdempotencyConflict:
        raise _error(409, 'idempotency_conflict', 'Idempotency key conflicts with the prior request') from None
    except VersionConflict as exc:
        error = _error(409, 'version_conflict', 'Memory version changed')
        error.detail['current_version'] = exc.current
        raise error from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


@router.get('/sessions/{session_id}/records')
def list_records_http(session_id: ID, request: Request,
                      min_version: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
                      cursor: ID | None = None, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                      identity=Depends(require_permission('owner.read'))):
    from services.memory.read_records import MinimumVersionUnavailable, RecordCursorStale, list_records
    try:
        with request.app.state.memory_connect() as connection:
            return list_records(connection, identity, session_id, min_version, cursor, limit)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except RecordCursorStale:
        raise _error(409, 'stale_context', 'Record cursor is no longer current') from None
    except MinimumVersionUnavailable:
        raise _error(503, 'unavailable', 'Minimum version is not available') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None


from services.memory.recall_models import ByQuery, Recall


class CompactBudget(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    tokens: Annotated[int, Field(ge=1, le=32768)]
    encoding: Literal['o200k_base']


class StoredCompact(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['stored']
    if_version: Annotated[int, Field(ge=0, le=2147483647)]
    max_through_seq: Annotated[int, Field(ge=0, le=2147483647)]
    keep_recent_turns: Annotated[int, Field(ge=0, le=32)]
    budget: CompactBudget


@router.post('/sessions/{session_id}/compact')
def compact_http(session_id: ID, body: dict, request: Request, identity=Depends(require_permission(None))):
    from pydantic import ValidationError
    from services.memory.commit_clock import CommitTimeUnavailable, persist_checkpoint_commit_time
    from services.memory.compact import compact_stored, compact_transient
    from services.memory.compact_models import TransientCompact
    from services.memory.events import InvalidEvent, MemoryDisabled, StaleContext
    from services.memory.policies import VersionConflict
    from services.memory.working_state import BudgetTooSmall, WorkingStateUnavailable
    if body.get('mode') == 'transient':
        if 'transient.compact' not in identity.permissions:
            raise _error(403, 'forbidden', 'Permission denied')
        model, handler = TransientCompact, compact_transient
    elif body.get('mode') == 'stored':
        if not {'session.read', 'session.compact'}.issubset(identity.permissions):
            raise _error(403, 'forbidden', 'Permission denied')
        model, handler = StoredCompact, compact_stored
    else:
        raise _error(400, 'invalid_request', 'Invalid compact mode')
    try:
        command = model.model_validate(body)
    except ValidationError:
        raise _error(400, 'invalid_request', 'Invalid compact request') from None
    try:
        with request.app.state.memory_connect() as connection:
            result = handler(connection, identity, session_id,
                             command.model_dump(mode='json', by_alias=True, exclude_none=True))
        if result.get('checkpoint_id'):
            with request.app.state.memory_connect() as connection:
                persist_checkpoint_commit_time(connection, result['checkpoint_id'])
        return result
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Permission denied')
    except InvalidEvent:
        raise _error(422, 'invalid_event', 'Transcript events are inconsistent') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Stored compact requires reading and writing') from None
    except VersionConflict as exc:
        error = _error(409, 'version_conflict', 'Memory version changed')
        error.detail['current_version'] = exc.current
        raise error from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Compact sources changed during processing') from None
    except BudgetTooSmall as exc:
        error = _error(422, 'budget_too_small', 'Working history does not fit')
        error.detail['min_tokens'] = exc.minimum
        raise error from None
    except (WorkingStateUnavailable, psycopg.Error, CommitTimeUnavailable):
        raise _error(503, 'unavailable', 'Compact is unavailable') from None


@router.get('/sessions/{session_id}/state')
def working_state_http(session_id: ID, request: Request,
                       min_version: Annotated[int | None, Query(ge=0, le=2147483647)] = None,
                       checkpoint_id: ID | None = None,
                       budget_tokens: Annotated[int, Query(ge=1, le=32768)] = 8192,
                       identity=Depends(require_permission('session.read'))):
    from services.memory.events import StaleContext
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.working_state import BudgetTooSmall, WorkingStateUnavailable, get_working_state
    try:
        with request.app.state.memory_connect() as connection:
            return get_working_state(connection, identity, session_id, min_version, checkpoint_id, budget_tokens)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Checkpoint is no longer current') from None
    except BudgetTooSmall as exc:
        error = _error(422, 'budget_too_small', 'Working history does not fit')
        error.detail['min_tokens'] = exc.minimum
        raise error from None
    except (MinimumVersionUnavailable, WorkingStateUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required state is unavailable') from None


@router.post('/sessions/{session_id}/occurrences')
def occurrences_http(session_id: ID, body: dict, request: Request,
                     identity=Depends(require_permission('product.dispatch'))):
    from pydantic import TypeAdapter, ValidationError
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.occurrence_attempts import AttemptConflict
    from services.memory.occurrence_dispatch import OccurrenceNotFound, ack, claim, poll
    from services.memory.occurrence_models import Ack, Claim, OccurrenceAction
    from services.memory.profile_projection_client import ProfileUnavailable
    from services.memory.read_records import MinimumVersionUnavailable
    try:
        command = TypeAdapter(OccurrenceAction).validate_python(body)
    except ValidationError:
        raise _error(400, 'invalid_request', 'Invalid occurrence action') from None
    try:
        with request.app.state.memory_connect() as connection:
            if isinstance(command, Claim):
                return claim(connection, identity, session_id, command.occurrence_id,
                             command.record_rev, command.attempt_id)
            if isinstance(command, Ack):
                return ack(connection, identity, session_id, command.occurrence_id,
                           command.attempt_id, command.outcome, command.channel_receipt)
            return poll(connection, identity, session_id, command.limit)
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory is disabled') from None
    except OccurrenceNotFound:
        raise _error(404, 'not_found', 'Occurrence is unavailable') from None
    except AttemptConflict:
        raise _error(409, 'occurrence_unavailable', 'Occurrence is unavailable for this attempt') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Occurrence state changed') from None
    except (ProfileUnavailable, MinimumVersionUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required state is unavailable') from None


@router.post('/sessions/{session_id}/recall')
def recall_http(session_id: ID, body: Recall, request: Request,
                identity=Depends(require_permission('memory.search'))):
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.recall import InvalidRecallTime, RecallConfigurationUnavailable, recall_sources
    from services.memory.engine_search import search_hindsight
    from services.memory.vector_search import semantic_references
    from services.memory.context import ContextUnavailable
    from services.memory.working_state import WorkingStateUnavailable
    from services.memory.profile_projection_client import ProfileUnavailable
    if not isinstance(body.lookup, ByQuery) and any(ref.authority != 'service' for ref in body.lookup.by_refs):
        raise _error(422, 'invalid_event', 'Client references cannot be opened by the service')
    if body.filters is not None and body.filters.area == 'profile':
        if identity.config.get('profile_integration', False) is False:
            raise _error(403, 'forbidden', 'Profile integration is disabled')
    if body.view is not None and body.view.mode not in ('live', 'known', 'at', 'between', 'changes'):
        raise _error(503, 'unavailable', 'Requested view is not yet available')
    if body.filters and body.filters.same_contact:
        if (body.filters.area != 'relation' or body.filters.kinds or body.filters.known_at or
                not isinstance(body.lookup, ByQuery) or body.view is None or body.view.mode != 'live' or
                body.purpose != 'direct_answer' or body.anchor_packet_id is not None):
            raise _error(422, 'invalid_event', 'Contact-only search requires a live direct answer')
    try:
        with request.app.state.memory_connect() as connection:
            parsed = body.model_dump(mode='python', by_alias=True, exclude_none=True)
            if (body.purpose == 'owner_view' and identity.config.get('profile_integration') is True
                    and (body.filters is None or body.filters.area in (None,'profile'))):
                if body.view is not None and body.view.mode == 'changes':
                    from services.memory.profile_owner_changes import changes
                    return changes(connection,identity,session_id,parsed,
                                   include_local=body.filters is None or body.filters.area is None)
                from services.memory.profile_owner_recall import recall_owner
                return recall_owner(connection,identity,session_id,parsed,
                                    include_local=body.filters is None or body.filters.area is None)
            if body.filters is not None and body.filters.area == 'profile':
                if body.view is not None and body.view.mode == 'changes':
                    from services.memory.profile_changes import changes
                    return changes(connection, identity, session_id, parsed)
                from services.memory.profile_recall import recall_profile
                return recall_profile(connection, identity, session_id, parsed)
            if (body.view is not None and body.view.mode == 'changes'
                    and identity.config.get('profile_integration') is True
                    and (body.filters is None or body.filters.area is None)):
                from services.memory.profile_changes import changes
                return changes(connection, identity, session_id, parsed, include_local=True)
            from services.memory.lexical_query import has_websearch_constraints
            constrained = has_websearch_constraints((parsed.get('lookup') or {}).get('query'))
            same_contact = bool(body.filters and body.filters.same_contact)
            private_semantic = bool(same_contact and (body.filters.semantic_only or body.filters.hybrid))
            candidates = [] if constrained or same_contact else search_hindsight(connection, identity, session_id, parsed)
            vectors = [] if constrained or (same_contact and not private_semantic) else semantic_references(
                connection, identity, session_id, parsed)
            if (isinstance(body.lookup, ByQuery) and identity.config.get('profile_integration') is True
                    and (body.filters is None or body.filters.area is None)):
                from services.memory.profile_recall import recall_profile
                return recall_profile(connection, identity, session_id, parsed, include_local=True,
                                      semantic_documents=candidates, vector_refs=vectors)
            by_refs_with_optional_profile = (not isinstance(body.lookup, ByQuery)
                and identity.config.get('profile_integration') is True
                and (body.filters is None or body.filters.area is None))
            result = recall_sources(connection, identity, session_id,
                                    parsed | {'limit':32} if by_refs_with_optional_profile else parsed,
                                    candidates, vectors)
            # A profile_view reference uses the same public Ref shape as a
            # local source. Reopen unresolved references with the owner; keep
            # fully local requests independent of its availability.
            if by_refs_with_optional_profile:
                found = {(hit['evidence']['ref']['id'],hit['evidence']['ref']['rev']) for hit in result['hits']}
                if any((ref.id,ref.rev) not in found for ref in body.lookup.by_refs):
                    from services.memory.profile_recall import recall_profile
                    return recall_profile(connection, identity, session_id, parsed, include_local=True)
                result['hits'] = result['hits'][:body.limit]
            return result
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except InvalidRecallTime:
        raise _error(422, 'invalid_event', 'Knowledge time cannot be in the future') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Context packet is no longer current') from None
    except (MinimumVersionUnavailable, RecallConfigurationUnavailable, ContextUnavailable, WorkingStateUnavailable, ProfileUnavailable):
        raise _error(503, 'unavailable', 'Required state is unavailable') from None
    except psycopg.Error:
        raise _error(503, 'unavailable', 'Memory storage unavailable') from None

from services.memory.context_models import Context


class AddressRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    turn_id: ID
    min_version: int = Field(ge=0, le=2147483647)
    policy_epoch: int = Field(ge=0, le=2147483647)
    branch_rev: int = Field(ge=0, le=2147483647)


@router.post('/sessions/{session_id}/address-preference')
def address_http(session_id: ID, body: AddressRequest, request: Request,
                 identity=Depends(require_permission('memory.context'))):
    return _address_http(session_id, body, request, identity, personal=False)


@router.post('/sessions/{session_id}/personal-address-preference')
def personal_address_http(session_id: ID, body: AddressRequest, request: Request,
                          identity=Depends(require_permission('memory.pair_address'))):
    return _address_http(session_id, body, request, identity, personal=True)


def _address_http(session_id, body, request, identity, *, personal):
    from services.memory.address import read_address, read_personal_address
    from services.memory.context import ContextUnavailable
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.read_records import MinimumVersionUnavailable, RecordCursorStale
    try:
        connect = getattr(request.app.state, 'address_connect', request.app.state.memory_connect)
        with connect() as connection:
            operation = read_personal_address if personal else read_address
            return operation(connection, identity, session_id, body.model_dump())
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Address preference is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except (StaleContext, RecordCursorStale):
        raise _error(409, 'stale_context', 'Address preference is no longer current') from None
    except (ContextUnavailable, MinimumVersionUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Address preference is unavailable') from None


class TurnInputsRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    turn_id: ID
    packet_id: ID


@router.post('/sessions/{session_id}/turn-inputs')
def turn_inputs_http(session_id: ID, body: TurnInputsRequest, request: Request,
                     identity=Depends(require_permission('context.read'))):
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.turn_inputs import read_turn_inputs
    from services.memory.profile_projection_client import ProfileUnavailable, revalidate_packet
    try:
        started = monotonic()
        connect = request.app.state.memory_connect
        if body.turn_id == 'course':
            connect = getattr(request.app.state, 'course_turn_connect', connect)
        with connect() as connection:
            result = read_turn_inputs(connection, identity, session_id, body.model_dump())
            before = monotonic()
            profile, inputs = revalidate_packet(connection, identity, session_id, body.packet_id)
            after = monotonic()
            if profile is not None:
                result = read_turn_inputs(connection, identity, session_id, body.model_dump())
                result['profile_snapshot'] = profile.snapshot
                result['dictionary_revision'] = profile.dictionary
                result['inputs'] = sorted(result['inputs'] + inputs, key=lambda item:item['block_index'])
            if body.turn_id == 'course' and os.getenv('COURSES_TIMINGS') == '1':
                print('course memory grant ms', round(1000 * (before - started)),
                      round(1000 * (after - before)), round(1000 * (monotonic() - after)), flush=True)
            return result
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Context packet is no longer current') from None
    except (ProfileUnavailable, MinimumVersionUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required context is unavailable') from None


@router.post('/sessions/{session_id}/context')
def context_http(session_id: ID, body: Context, request: Request,
                 identity=Depends(require_permission('memory.context'))):
    from services.memory.context import ContextUnavailable, prepare_context
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.read_records import MinimumVersionUnavailable
    from services.memory.recall import InvalidRecallTime
    from services.memory.engine_search import search_hindsight
    from services.memory.vector_search import semantic_references
    from services.memory.engine_summaries import fetch_summaries
    from services.memory.working_state import BudgetTooSmall, WorkingStateUnavailable
    from services.memory.profile_projection_client import ProfileUnavailable, capture, revalidate_packet
    try:
        with request.app.state.memory_connect() as connection:
            parsed = body.model_dump(mode='python', by_alias=True, exclude_none=True)
            profile = capture(connection, identity, session_id, parsed)
            if profile is not None and parsed.get('query') and parsed.get('anchor_packet_id'):
                # Validate the requested turn, purpose and view before sending
                # any profile values to an optional embedding provider.
                from services.memory.packets import checked_anchor, grant_fingerprint
                from services.memory.policies import lock_authorized_session
                from services.memory.scope import lock_current_identity
                with connection.transaction():
                    lock_current_identity(connection, identity)
                    session = lock_authorized_session(connection, identity, session_id)
                    scope = (identity.app_id,) + tuple(session[:3])
                    policy = connection.execute('''SELECT read_enabled,policy_epoch FROM memory_pair_policies
                      WHERE (app_id,tenant_id,user_id,persona_id)=(%s,%s,%s,%s) FOR SHARE''', scope).fetchone()
                    if not policy or not policy[0]:
                        raise MemoryDisabled()
                    version = connection.execute('''SELECT version FROM memory_subject_versions
                      WHERE (app_id,tenant_id,user_id)=(%s,%s,%s) FOR SHARE''', scope[:3]).fetchone()[0]
                    if parsed.get('min_version', 0) > version:
                        raise MinimumVersionUnavailable()
                    stamp = {'version':version,'policy_epoch':policy[1],'branch_rev':session[3]}
                    now = connection.execute('SELECT clock_timestamp()').fetchone()[0]
                    checked_anchor(connection, identity, session_id, parsed, scope, stamp,
                                   grant_fingerprint(connection, identity, scope), now)
            from services.memory.profile_vector_search import context_priority
            profile_priority = context_priority(identity.config, parsed, profile)
            candidates = search_hindsight(connection, identity, session_id, parsed)
            vectors = semantic_references(connection, identity, session_id, parsed)
            summaries = fetch_summaries(connection, identity, session_id, parsed)
            result = prepare_context(connection, identity, session_id, parsed, candidates, summaries, vectors, profile,
                                     profile_priority)
            if profile is not None:
                revalidate_packet(connection, identity, session_id, result['packet_id'])
            return result
    except ContactNotAuthorized:
        raise _error(403, 'forbidden', 'Session scope is not authorized') from None
    except MemoryDisabled:
        raise _error(403, 'memory_disabled', 'Memory reading is disabled') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Context packet is no longer current') from None
    except InvalidRecallTime:
        raise _error(422, 'invalid_event', 'Knowledge time cannot be in the future') from None
    except BudgetTooSmall as exc:
        error = _error(422, 'budget_too_small', 'Required context does not fit')
        error.detail['min_tokens'] = exc.minimum
        raise error from None
    except (ProfileUnavailable, ContextUnavailable, MinimumVersionUnavailable, WorkingStateUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Required context is unavailable') from None


class CourseRecheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    packet_id: ID
    source_id: ID
    proof_only: bool = False


class CourseContext(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    query: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    tokens: Literal[1024, 4096] = 1024
    recheck: CourseRecheck | None = None


@router.post('/sessions/{session_id}/course-context')
def course_context_http(session_id: ID, body: CourseContext, request: Request,
                        identity=Depends(require_permission('memory.context'))):
    from services.common.course_timing import HEADER, trace
    from services.memory.course_context import course_context
    from services.memory.events import MemoryDisabled, StaleContext
    from services.memory.profile_projection_client import ProfileUnavailable
    from services.memory.working_state import WorkingStateUnavailable
    try:
        with trace("memory", request.headers.get(HEADER)), request.app.state.memory_connect() as db:
            return course_context(db, identity, session_id, body.query, body.tokens,
                                  body.recheck.model_dump() if body.recheck else None)
    except (MemoryDisabled, ContactNotAuthorized):
        raise _error(403, 'forbidden', 'Course scope is not authorized') from None
    except StaleContext:
        raise _error(409, 'stale_context', 'Course context is stale') from None
    except (ProfileUnavailable, WorkingStateUnavailable, psycopg.Error):
        raise _error(503, 'unavailable', 'Course context is unavailable') from None
