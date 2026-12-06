"""Memory fact and explicit-command shapes, including temporal precision."""
from datetime import date, datetime
from math import isfinite
from typing import Annotated, Literal, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AwareDatetime, Field, StrictBool, StrictFloat, StrictInt, StrictStr, field_validator, model_validator

from services.memory.event_models import Counter, ID, Revision, ServiceRef, StrictModel, Text


def validate_zone_name(value):
    if value is not None:
        if not isinstance(value, str) or not 1 <= len(value) <= 128:
            raise ValueError('invalid timezone')
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('unknown IANA timezone') from None
    return value


def timestamp(value):
    if isinstance(value, str):
        try:
            datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            raise ValueError('expected an ISO datetime') from None
    elif not isinstance(value, datetime):
        raise ValueError('expected an ISO datetime')
    return value


class Instant(StrictModel):
    precision: Literal['instant']
    at: AwareDatetime
    zone: str | None = None
    _time = field_validator('at', mode='before')(timestamp)
    _zone = field_validator('zone')(validate_zone_name)

    @model_validator(mode='after')
    def validate_optional(self):
        if 'zone' in self.model_fields_set and self.zone is None:
            raise ValueError('zone must be omitted or be an IANA timezone')
        return self


class Day(StrictModel):
    precision: Literal['day']
    date: date
    zone: str | None
    _zone = field_validator('zone')(validate_zone_name)

    @field_validator('date', mode='before')
    @classmethod
    def date_string(cls, value):
        if not isinstance(value, str):
            raise ValueError('date must be an ISO date')
        return value


class Range(StrictModel):
    precision: Literal['range', 'approximate']
    from_: AwareDatetime = Field(alias='from')
    before: AwareDatetime
    zone: str | None = None
    _time = field_validator('from_', 'before', mode='before')(timestamp)
    _zone = field_validator('zone')(validate_zone_name)

    @model_validator(mode='after')
    def interval(self):
        if self.before <= self.from_:
            raise ValueError('time range must be nonempty')
        if 'zone' in self.model_fields_set and self.zone is None:
            raise ValueError('zone must be omitted or be an IANA timezone')
        return self


class AfterEvent(StrictModel):
    precision: Literal['after_event']
    trigger: ServiceRef | None = None

    @model_validator(mode='after')
    def validate_trigger(self):
        if 'trigger' in self.model_fields_set and self.trigger is None:
            raise ValueError('trigger must be omitted or be a service reference')
        return self


class Weekly(StrictModel):
    precision: Literal['weekly']
    weekday: Literal['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU']
    zone: str | None
    _zone = field_validator('zone')(validate_zone_name)


class Unknown(StrictModel):
    precision: Literal['unknown']


When = Annotated[Union[Instant, Day, Range, AfterEvent, Weekly, Unknown], Field(discriminator='precision')]


class Fact(StrictModel):
    field: ID
    value: StrictStr | StrictBool | StrictInt | StrictFloat
    kind: Literal['stated_preference', 'reported_plan', 'reported_event', 'agent_advice', 'hypothesis',
                  'fiction', 'stated_fact', 'reminder_request']
    effective_at: AwareDatetime | None = None
    when: When | None = None
    effective_until: AwareDatetime | None = None
    until_event: ServiceRef | None = None
    review_after: AwareDatetime | None = None
    outcome: Literal['planned', 'moved', 'cancelled', 'occurred', 'unknown'] | None = None
    deliver_before: AwareDatetime | None = None
    _time = field_validator('effective_at', 'effective_until', 'review_after', 'deliver_before', mode='before')(timestamp)

    @field_validator('value')
    @classmethod
    def validate_value(cls, value):
        if isinstance(value, str) and len(value) > 4096:
            raise ValueError('value is too long')
        if isinstance(value, float) and not isfinite(value):
            raise ValueError('value must be finite')
        return value

    @model_validator(mode='after')
    def validate_fact(self):
        for key in ('effective_at', 'when', 'effective_until', 'until_event', 'review_after', 'outcome', 'deliver_before'):
            if key in self.model_fields_set and getattr(self, key) is None:
                raise ValueError(f'{key} must be omitted or have a value')
        if self.effective_at and self.effective_until and self.effective_until <= self.effective_at:
            raise ValueError('effective interval must be nonempty')
        if self.kind != 'reminder_request' and self.deliver_before is not None:
            raise ValueError('deliver_before applies only to reminders')
        return self


class InlineSource(StrictModel):
    id: ID
    rev: Revision
    speaker: ID
    origin: Literal['form', 'import', 'inference', 'conversation']
    at: AwareDatetime
    modality: Literal['text', 'voice', 'structured']
    text: Text
    source_zone: str | None = None
    _time = field_validator('at', mode='before')(timestamp)
    _zone = field_validator('source_zone')(validate_zone_name)

    @model_validator(mode='after')
    def validate_zone(self):
        if 'source_zone' in self.model_fields_set and self.source_zone is None:
            raise ValueError('source_zone must be omitted or be an IANA timezone')
        return self


class Refs(StrictModel):
    refs: Annotated[list[ServiceRef], Field(min_length=1, max_length=16)]


class Inline(StrictModel):
    inline: InlineSource


class Remember(StrictModel):
    op: Literal['remember']
    fact: Fact
    basis: Refs | Inline
    write_ref: ID
    area: Literal['profile', 'relation', 'scene']


class Revise(StrictModel):
    op: Literal['revise']
    if_version: Counter
    record_id: ID
    fact: Fact
    basis: Refs | Inline
    write_ref: ID
    area: Literal['profile', 'relation', 'scene']
