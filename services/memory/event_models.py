"""Validated event envelopes; persistence and authorization are separate."""
from datetime import datetime
from typing import Annotated, Literal, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator

ID = Annotated[str, StringConstraints(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$')]
Revision = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
Counter = Annotated[int, Field(strict=True, ge=0, le=2147483647)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=16000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Meta(StrictModel):
    event_id: ID
    turn_id: ID
    source_id: ID
    source_rev: Revision
    speaker: ID
    role: Literal['user', 'persona', 'agent', 'tool', 'importer']
    origin: Literal['conversation', 'form', 'import', 'inference', 'tool']
    at: AwareDatetime
    modality: Literal['text', 'voice', 'structured']
    source_zone: Annotated[str, StringConstraints(min_length=1, max_length=128)] | None = None

    @field_validator('at', mode='before')
    @classmethod
    def require_datetime_string(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError('at must be an ISO datetime')
        if isinstance(value, str):
            try:
                datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                raise ValueError('at must be an ISO datetime') from None
        return value

    @field_validator('source_zone')
    @classmethod
    def valid_zone(cls, value):
        if value is not None:
            try:
                ZoneInfo(value)
            except (ZoneInfoNotFoundError, ValueError):
                raise ValueError('unknown IANA timezone') from None
        return value

    @model_validator(mode='after')
    def zone_cannot_be_null(self):
        if 'source_zone' in self.model_fields_set and self.source_zone is None:
            raise ValueError('source_zone must be omitted or be an IANA zone')
        return self


class ServiceRef(StrictModel):
    authority: Literal['service']
    id: ID
    rev: Revision


class Message(StrictModel):
    kind: Literal['message']
    text: Text
    stage: Literal['final_input', 'generated']


class Delivery(StrictModel):
    kind: Literal['delivery']
    target: ServiceRef
    confirmed: Literal['shown', 'played']
    prefix_chars: Annotated[int, Field(strict=True, ge=0, le=16000)]


class ToolCall(StrictModel):
    kind: Literal['tool_call']
    call_id: ID
    name: ID
    arguments: Text


class ToolResult(StrictModel):
    kind: Literal['tool_result']
    call_id: ID
    result: Text
    status: Literal['completed', 'failed', 'cancelled']


class Handoff(StrictModel):
    kind: Literal['handoff']
    from_: ID = Field(alias='from')
    to: ID
    call_id: ID


class TurnEnd(StrictModel):
    kind: Literal['turn_end']


Payload = Annotated[Union[Message, Delivery, ToolCall, ToolResult, Handoff, TurnEnd], Field(discriminator='kind')]


class Event(StrictModel):
    meta: Meta
    data: Payload


class Attestation(StrictModel):
    from_seq: Revision
    through_seq: Revision
    stream: ID

    @model_validator(mode='after')
    def ordered_range(self):
        if self.from_seq > self.through_seq:
            raise ValueError('attestation range is reversed')
        return self


class Append(StrictModel):
    event: Event
    write_ref: ID
    policy_epoch: Counter
    branch_rev: Counter
    attests: Attestation | None = None

    @model_validator(mode='after')
    def attestation_cannot_be_null(self):
        if 'attests' in self.model_fields_set and self.attests is None:
            raise ValueError('attests must be omitted or be an object')
        return self
