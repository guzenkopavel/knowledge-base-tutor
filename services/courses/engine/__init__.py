"""LearningEngine v1. Internal only. No transport or vendor imports."""

from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, Field, JsonValue

Action = Literal[
    "describe",
    "validateEdition",
    "bindEnrollment",
    "readPath",
    "prepareTask",
    "evaluate",
    "skip",
    "readOutcome",
    "reconcile",
    "invalidate",
    "exportState",
    "validateImport",
    "restore",
    "verify",
    "revoke",
    "erase",
]
Id = Annotated[str, Field(min_length=1, max_length=256)]
Object = dict[str, JsonValue]


class Command(BaseModel, frozen=True):
    """One logical step. Retry reads use the same scope, generation, operation and step IDs.

    payload by action:
      validateEdition/bindEnrollment: manifest
      prepareTask: activity, attemptId
      evaluate/skip: attemptId, assisted, text (evaluate only), completedLessons (after a review)
      readOutcome/reconcile: originalAction, original payload fields
      invalidate: attemptId, reason
      validateImport/restore/verify: snapshot, manifest
    """

    version: Literal["1"] = "1"
    action: Action
    scope: Id
    enrollment_id: Id
    operation_id: Id
    step_id: Id
    generation: int = Field(ge=1)
    expected_version: int = Field(ge=0)
    timeout_s: float = Field(default=120, gt=0, allow_inf_nan=False)
    payload: Object = Field(default_factory=dict, repr=False)


class Result(BaseModel, frozen=True):
    """Only confirmed effects may advance the path. Never serialize directly to HTTP.

    describe: capabilities, exact, versions, languages, types
    prepareTask: card {prompt, cue}
    evaluate/skip: criteria, receipt, dueAt
    readPath/exportState: activityId, dueAt
    validateImport/restore/verify: exact, differences
    """

    version: Literal["1"] = "1"
    state: Literal["confirmed", "unknown", "rejected", "requires_review"]
    data: Object = Field(default_factory=dict, repr=False)
    revision: str = ""
    reason: str = ""


class Snapshot(BaseModel):
    """Transfer projection. Keep private mappings and raw answers outside this object."""

    schemaVersion: Literal["1"]
    enrollmentId: Id
    edition: Id
    editionId: Id
    manifestDigest: Id
    nextActivityId: Id | None
    lessonId: Id | None
    paused: bool
    generation: int = Field(ge=1)
    lastSeq: int = Field(ge=0)
    stage: Id
    materials: Object
    goals: Object
    criteria: Object
    current: Object | None
    attempts: list[Object]
    assistance: list[Object]
    results: list[Object]
    due: Object


class LearningEngine(Protocol):
    def execute(self, command: Command) -> Result: ...
