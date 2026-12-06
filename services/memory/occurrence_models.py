"""Validated v1 dispatcher commands; execution requires separate authorization."""
from typing import Annotated, Literal, Union

from pydantic import Field, model_validator

from services.memory.event_models import ID, Revision, StrictModel


class Poll(StrictModel):
    action: Literal['poll']
    limit: Annotated[int, Field(strict=True, ge=1, le=32)] = 25


class Claim(StrictModel):
    action: Literal['claim']
    occurrence_id: ID
    record_rev: Revision
    attempt_id: ID


class Ack(StrictModel):
    action: Literal['ack']
    occurrence_id: ID
    attempt_id: ID
    outcome: Literal['delivered', 'not_sent', 'unknown']
    channel_receipt: ID | None = None

    @model_validator(mode='after')
    def valid_receipt(self):
        if 'channel_receipt' in self.model_fields_set and self.channel_receipt is None:
            raise ValueError('receipt cannot be null')
        if self.outcome == 'delivered' and self.channel_receipt is None:
            raise ValueError('delivery requires a receipt')
        return self


OccurrenceAction = Annotated[Union[Poll, Claim, Ack], Field(discriminator='action')]
