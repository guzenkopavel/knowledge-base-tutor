"""Typed request for the private profile-evidence authority."""
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, field_validator, model_validator

from services.memory.event_models import ID, StrictModel
from services.memory.fact_models import Fact, timestamp


class Scope(StrictModel):
    tenant: ID
    user: ID
    persona: ID
    relation: ID
    channel: ID
    audience: Literal['private', 'group']
    scene: ID | None
    branch: ID


class Qualifier(StrictModel):
    domain: ID | None = None
    situation: ID | None = None

    @model_validator(mode='after')
    def no_nulls(self):
        if any(key in self.model_fields_set and getattr(self, key) is None for key in ('domain', 'situation')):
            raise ValueError('qualifier values must be omitted or present')
        return self


class EvidenceRequest(StrictModel):
    user: ID
    proof: ID
    fact: Fact
    qualifier: Qualifier
    purpose: Literal['ingest', 'read']
    scope: Scope
    as_of: AwareDatetime
    known_at: AwareDatetime
    _times = field_validator('as_of', 'known_at', mode='before')(timestamp)


class EvidenceIngestRequest(StrictModel):
    """Ingest scope is resolved from a Memory-owned proof, never the caller."""
    user: ID
    proof: ID
    fact: Fact
    qualifier: Qualifier
    as_of: AwareDatetime
    known_at: AwareDatetime
    _times = field_validator('as_of', 'known_at', mode='before')(timestamp)


class ConfirmationRequest(StrictModel):
    """Trusted Profile's explicit confirmation of one candidate revision."""
    user: ID
    intent_id: ID
    claim_id: ID
    claim_revision: Annotated[int, Field(ge=1, le=2147483647)]
    profile_version: Annotated[int, Field(ge=0, le=9223372036854775806)]
    fact: Fact
    qualifier: Qualifier
    proofs: Annotated[list[ID], Field(min_length=1, max_length=16)]

    @model_validator(mode='after')
    def valid_candidate(self):
        if self.fact.kind != 'hypothesis' or len(set(self.proofs)) != len(self.proofs):
            raise ValueError('confirmation requires a hypothesis and distinct proofs')
        return self


class ConfirmationDecision(StrictModel):
    user: ID
    intent_id: ID
    request_hash: Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
    decision: Literal['commit', 'abort']
