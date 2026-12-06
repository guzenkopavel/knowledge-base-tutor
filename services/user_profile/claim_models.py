"""Typed profile claims; unverified external evidence is handled separately."""
from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from services.memory.event_models import ID, Revision, StrictModel
from services.memory.fact_models import Fact


class ProfileFact(Fact):
    kind: Literal['stated_fact', 'stated_preference', 'reported_plan', 'reported_event', 'hypothesis']


class Setting(StrictModel):
    type: Literal['setting']
    form_id: ID


class Import(StrictModel):
    type: Literal['import']
    import_id: ID
    item_id: ID
    source_revision: Revision


class Memory(StrictModel):
    type: Literal['memory']
    proofs: Annotated[list[ID], Field(min_length=1, max_length=16)]

    @model_validator(mode='after')
    def unique_proofs(self):
        if len(set(self.proofs)) != len(self.proofs):
            raise ValueError('duplicate proof')
        return self


Basis = Annotated[Union[Setting, Import, Memory], Field(discriminator='type')]


class Qualifier(StrictModel):
    domain: ID | None = None
    situation: ID | None = None

    @model_validator(mode='after')
    def reject_nulls(self):
        if any(name in self.model_fields_set and getattr(self, name) is None for name in ('domain', 'situation')):
            raise ValueError('null qualifier')
        return self


class ClaimInput(StrictModel):
    fact: ProfileFact
    qualifier: Qualifier | None = None
    basis: Basis

    @model_validator(mode='after')
    def reject_null_qualifier(self):
        if 'qualifier' in self.model_fields_set and self.qualifier is None:
            raise ValueError('null qualifier')
        return self


class SetClaim(StrictModel):
    expected_profile_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    input: ClaimInput


class ReplaceClaim(StrictModel):
    action: Literal['replace']
    expected_profile_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    expected_revision: Revision
    input: ClaimInput


class ChangeClaimState(StrictModel):
    action: Literal['confirm', 'reject', 'forget']
    expected_profile_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    expected_revision: Revision


class ChangeMention(StrictModel):
    action: Literal['set_mention']
    expected_profile_version: Annotated[int, Field(strict=True, ge=0, le=9223372036854775806)]
    expected_revision: Revision
    initiative: Literal['allow', 'deny']


ClaimChange = Annotated[Union[ReplaceClaim, ChangeClaimState, ChangeMention], Field(discriminator='action')]
