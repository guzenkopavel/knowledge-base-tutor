"""Recall request shapes; time-view execution is handled by the reader."""
from typing import Annotated, Literal, Union

from pydantic import AwareDatetime, Field, StringConstraints, field_validator, model_validator

from services.memory.event_models import Counter, ID, Revision, StrictModel
from services.memory.fact_models import timestamp


class Ref(StrictModel):
    authority: Literal['service', 'client']
    id: ID
    rev: Revision


class ByRefs(StrictModel):
    by_refs: Annotated[list[Ref], Field(min_length=1, max_length=32)]


class ByQuery(StrictModel):
    query: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


class Filters(StrictModel):
    area: Literal['profile', 'relation', 'scene'] | None = None
    kinds: Annotated[list[Literal['stated_preference', 'reported_plan', 'reported_event', 'agent_advice',
                                 'hypothesis', 'fiction', 'stated_fact', 'reminder_request']],
                     Field(min_length=1, max_length=8)] | None = None
    event_from: AwareDatetime | None = None
    event_before: AwareDatetime | None = None
    known_at: AwareDatetime | None = None
    _time = field_validator('event_from', 'event_before', 'known_at', mode='before')(timestamp)

    @model_validator(mode='after')
    def valid_fields(self):
        for name in ('area', 'kinds', 'event_from', 'event_before', 'known_at'):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError('optional filters must not be null')
        if self.event_from and self.event_before and self.event_from >= self.event_before:
            raise ValueError('event interval must be nonempty')
        return self


class LiveView(StrictModel):
    mode: Literal['live']


class KnownView(StrictModel):
    mode: Literal['known']
    known_at: AwareDatetime
    _time = field_validator('known_at', mode='before')(timestamp)


class AtView(StrictModel):
    mode: Literal['at']
    valid_at: AwareDatetime
    known_at: AwareDatetime | None = None
    _time = field_validator('valid_at', 'known_at', mode='before')(timestamp)

    @model_validator(mode='after')
    def valid_optional(self):
        if 'known_at' in self.model_fields_set and self.known_at is None:
            raise ValueError('known_at must not be null')
        return self


class BetweenView(StrictModel):
    mode: Literal['between']
    from_: AwareDatetime = Field(alias='from')
    before: AwareDatetime
    known_at: AwareDatetime | None = None
    _time = field_validator('from_', 'before', 'known_at', mode='before')(timestamp)

    @model_validator(mode='after')
    def valid_interval(self):
        if self.from_ >= self.before or ('known_at' in self.model_fields_set and self.known_at is None):
            raise ValueError('invalid interval')
        return self


class ChangesView(StrictModel):
    mode: Literal['changes']
    since_version: Counter
    cursor: ID | None = None

    @model_validator(mode='after')
    def valid_cursor(self):
        if 'cursor' in self.model_fields_set and self.cursor is None:
            raise ValueError('cursor must not be null')
        return self


TimeView = Annotated[Union[LiveView, KnownView, AtView, BetweenView, ChangesView], Field(discriminator='mode')]


class Recall(StrictModel):
    lookup: ByRefs | ByQuery
    purpose: Literal['direct_answer', 'initiative', 'owner_view']
    filters: Filters | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=32)] = 25
    min_version: Counter | None = None
    view: TimeView | None = None
    anchor_packet_id: ID | None = None
    turn_id: ID | None = None

    @model_validator(mode='after')
    def valid_request(self):
        for name in ('filters', 'min_version', 'view', 'anchor_packet_id', 'turn_id'):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError('optional fields must not be null')
        if self.anchor_packet_id and not self.turn_id:
            raise ValueError('anchor requires turn_id')
        if self.view is not None and self.filters and self.filters.known_at is not None:
            raise ValueError('view and known_at cannot be combined')
        return self
