"""Transient client-owned transcript; references never grant service authority."""
from typing import Annotated, Literal, Union

from pydantic import Field

from services.memory.event_models import (Counter, Handoff, ID, Message, Meta, Revision, StrictModel,
                                          ToolCall, ToolResult, TurnEnd)


class ClientRef(StrictModel):
    authority: Literal['client']
    id: ID
    rev: Revision


class ClientDelivery(StrictModel):
    kind: Literal['delivery']
    target: ClientRef
    confirmed: Literal['shown', 'played']
    prefix_chars: Annotated[int, Field(strict=True, ge=0, le=16000)]


ClientPayload = Annotated[Union[Message, ClientDelivery, ToolCall, ToolResult, Handoff, TurnEnd],
                          Field(discriminator='kind')]


class ClientEvent(StrictModel):
    meta: Meta
    data: ClientPayload


class ClientRow(StrictModel):
    seq: Revision
    event: ClientEvent


class ClientBudget(StrictModel):
    tokens: Annotated[int, Field(strict=True, ge=1, le=32768)]
    encoding: Literal['o200k_base']


class TransientCompact(StrictModel):
    mode: Literal['transient']
    rows: Annotated[list[ClientRow], Field(max_length=512)]
    max_through_seq: Counter
    keep_recent_turns: Annotated[int, Field(strict=True, ge=0, le=32)]
    budget: ClientBudget
