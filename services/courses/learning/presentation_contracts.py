"""Public presentation controls and delivery receipts."""

from typing import Literal

from pydantic import Field

from .contracts import Address, Part, Receipt, ToolCapability
from .port import Count, Id, Record, Version


class PresentationAction(Record):
    generation: Version
    actionId: Id
    presentationId: Id
    presentationVersion: str
    revision: Version


class ControlAction(Record):
    type: Literal["take_control", "return_control", "reset"]


class ControlPause(Record):
    type: Literal["pause"]
    time: float | None = None


class ControlSeek(Record):
    type: Literal["seek"]
    time: float


class ControlStep(Record):
    type: Literal["step"]
    direction: Literal[-1, 1]


class ControlSelect(Record):
    type: Literal["select"]
    address: Address | None


class ControlPlay(Record):
    type: Literal["play"]
    deviceVersion: Version


class ControlDevice(Record):
    type: Literal["device"]
    deviceId: Id
    motion: bool


class ControlRate(Record):
    type: Literal["rate"]
    rate: Literal[0.5, 1]


class PresentationControl(PresentationAction):
    toolCapabilities: list[ToolCapability] | None = None
    control: (
        ControlAction
        | ControlPause
        | ControlSeek
        | ControlStep
        | ControlSelect
        | ControlPlay
        | ControlDevice
        | ControlRate
    )


class PresentationReceipt(Record):
    kind: Literal["shown", "played", "interrupted", "unknown"]
    parts: list[Part] = Field(max_length=6)
    address: Address
    markIds: list[Id] = Field(default_factory=list, max_length=32)
    selection: Address | None = None


class PresentationObserve(PresentationAction):
    sequence: Count
    receipt: PresentationReceipt
    toolCapabilities: list[ToolCapability] | None = None


class PresentationConsent(PresentationAction):
    decision: Literal["accept", "decline"]


ROUTES = {
    "masteryPresentationControl": (
        "/enrollments/{id}/mastery/presentations/control",
        PresentationControl,
        Receipt,
    ),
    "masteryPresentationObserve": (
        "/enrollments/{id}/mastery/presentations/observe",
        PresentationObserve,
        Receipt,
    ),
    "masteryPresentationConsent": (
        "/enrollments/{id}/mastery/presentations/consent",
        PresentationConsent,
        Receipt,
    ),
}
