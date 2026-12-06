"""Public request for a bounded Memory context packet."""
from typing import Annotated, Literal
from pydantic import Field, StringConstraints, model_validator
from services.memory.compact_models import ClientBudget
from services.memory.event_models import Counter, ID, StrictModel
from services.memory.recall_models import Ref, TimeView


class Context(StrictModel):
    purpose: Literal['direct_answer', 'initiative']
    budget: ClientBudget
    query: Annotated[str, StringConstraints(min_length=1, max_length=2048)] | None = None
    min_version: Counter | None = None
    already_present: Annotated[list[Ref], Field(max_length=128)] | None = None
    checkpoint_id: ID | None = None
    view: TimeView | None = None
    anchor_packet_id: ID | None = None
    turn_id: ID | None = None

    @model_validator(mode='after')
    def valid_request(self):
        for name in ('query', 'min_version', 'already_present', 'checkpoint_id', 'view', 'anchor_packet_id', 'turn_id'):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError('optional fields must not be null')
        if self.anchor_packet_id and not self.turn_id:
            raise ValueError('anchor requires turn_id')
        if any(ref.authority != 'service' for ref in self.already_present or []):
            raise ValueError('already_present requires service refs')
        return self
