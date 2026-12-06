from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from services.memory.event_models import ID, StrictModel
from services.memory.fact_models import timestamp


class Scope(StrictModel):
    tenant: ID
    user: ID
    persona: ID
    relation: ID
    channel: ID
    audience: Literal['private', 'group']
    scene: ID | None
    branch: ID


class ViewRequest(StrictModel):
    read_id: ID
    purpose: Literal['direct_answer', 'initiative'] = 'direct_answer'
    scope: Scope
    as_of: AwareDatetime
    known_at: AwareDatetime
    mode: Literal['live', 'at', 'between', 'changes']
    valid_at: AwareDatetime | None = None
    from_: AwareDatetime | None = Field(default=None, alias='from')
    before: AwareDatetime | None = None
    since_profile_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775807)] | None = None
    profile_snapshot: ID | None = None
    fields: Annotated[list[ID], Field(max_length=100)] | None = None
    cursor: ID | None = None
    _times = field_validator('as_of', 'known_at', 'valid_at', 'from_', 'before', mode='before')(timestamp)

    @model_validator(mode='after')
    def validate_shape(self):
        for name in ('valid_at', 'from_', 'before', 'since_profile_version', 'profile_snapshot', 'fields', 'cursor'):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError('optional fields cannot be null')
        names = {'valid_at', 'from_', 'before', 'since_profile_version'}
        present = {name for name in names if getattr(self, name) is not None}
        expected = {'live': set(), 'at': {'valid_at'}, 'between': {'from_', 'before'},
                    'changes': {'since_profile_version'}}[self.mode]
        if present != expected or self.fields is not None and len(self.fields) != len(set(self.fields)):
            raise ValueError('invalid view parameters')
        return self
