"""Validated text gateway envelope; no authorization or side effects here."""
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from services.memory.event_models import Counter, ID, Meta, StrictModel


class GatewayMessage(StrictModel):
    role: Literal['system', 'user', 'assistant']
    content: Annotated[str, StringConstraints(min_length=1, max_length=16000)]


class GatewayInput(StrictModel):
    index: Annotated[int, Field(strict=True, ge=0, le=127)]
    selected: Annotated[bool, Field(strict=True)]
    meta: Meta


class GatewayOutput(StrictModel):
    selected: Annotated[bool, Field(strict=True)]
    meta: Meta


class GatewayBudget(StrictModel):
    tokens: Annotated[int, Field(strict=True, ge=1, le=32768)]
    encoding: Literal['o200k_base']


class GatewayMemory(StrictModel):
    capture: Literal['off', 'selected', 'all']
    inject: Literal['off', 'gateway']
    policy_epoch: Counter
    branch_rev: Counter
    inputs: Annotated[list[GatewayInput], Field(max_length=128)] | None = None
    output: GatewayOutput | None = None
    write_ref: ID | None = None
    client_packet_id: ID | None = None
    budget: GatewayBudget | None = None
    purpose: Literal['direct_answer', 'initiative'] | None = None

    @model_validator(mode='after')
    def check_modes(self):
        supplied = self.model_fields_set
        optional = {'inputs', 'output', 'write_ref', 'client_packet_id', 'budget', 'purpose'}
        if any(name in supplied and getattr(self, name) is None for name in optional):
            raise ValueError('optional fields must be omitted instead of null')
        if self.capture == 'off':
            if supplied & {'inputs', 'output', 'write_ref'}:
                raise ValueError('capture fields are forbidden when capture is off')
        elif not {'inputs', 'write_ref'} <= supplied:
            raise ValueError('capture requires a manifest and write authority')
        if self.inject == 'gateway':
            if not {'budget', 'purpose'} <= supplied or 'client_packet_id' in supplied:
                raise ValueError('gateway injection requires budget and purpose')
        elif supplied & {'budget', 'purpose'}:
            raise ValueError('injection settings are forbidden when injection is off')
        return self


class GatewayRequest(StrictModel):
    model: ID
    messages: Annotated[list[GatewayMessage], Field(min_length=1, max_length=128)]
    stream: Annotated[bool, Field(strict=True)] = False
    memory: GatewayMemory | None = None

    @model_validator(mode='after')
    def check_manifest(self):
        if 'memory' in self.model_fields_set and self.memory is None:
            raise ValueError('memory must be omitted instead of null')
        memory = self.memory
        if memory is None or memory.capture == 'off':
            return self
        seen = set()
        for item in memory.inputs:
            if item.index >= len(self.messages) or item.index in seen:
                raise ValueError('manifest contains a duplicate or invalid index')
            seen.add(item.index)
            role = self.messages[item.index].role
            if (role == 'system' or role == 'user' and item.meta.role != 'user'
                    or role == 'assistant' and item.meta.role not in ('persona', 'agent')):
                raise ValueError('manifest role does not match the message')
        if memory.output and memory.output.meta.role not in ('persona', 'agent'):
            raise ValueError('output role must identify the assistant')
        return self

    def upstream_body(self):
        """Remove private memory controls before using a configured provider."""
        return self.model_dump(mode='json', exclude={'memory'}, exclude_unset=True)

    def captured_inputs(self):
        """Select declared messages only; caller still authorizes each source."""
        if self.memory is None or self.memory.capture == 'off':
            return []
        return [(item, self.messages[item.index]) for item in self.memory.inputs
                if self.memory.capture == 'all' or item.selected]

    def capture_output(self):
        if self.memory is None or self.memory.capture == 'off' or self.memory.output is None:
            return False
        return self.memory.capture == 'all' or self.memory.output.selected
