"""Versioned internal subject boundary. Never expose commands or transfers to Web."""

from typing import Annotated, Literal, Protocol, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_serializer,
    model_validator,
)

Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")]
Version = Annotated[int, Field(ge=1)]
Count = Annotated[int, Field(ge=0)]
Mode = Literal["training", "assessment", "diagnostic", "transfer", "review"]
Subject = Literal["motion.v1", "appsec.v1"]


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, frozen=True, allow_inf_nan=False
    )


class Scope(Record):
    app: Id
    tenant: Id
    subject: Id
    enrollmentId: Id


class Binding(Record):
    scope: Scope
    generation: Version
    stateVersion: Count
    editionId: Id


class Criterion(Record):
    criterionId: Id
    revision: Version
    assistance: list[Id]


class Attempt(Record):
    attemptId: Id
    stepId: Id
    variantId: Id
    variantRevision: Version
    mode: Mode
    workRevision: Version
    criteria: list[Criterion] = Field(min_length=1)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({item.criterionId for item in self.criteria}) != len(self.criteria):
            raise ValueError("duplicate criterion")
        return self


class Command(Binding):
    schemaVersion: Literal["2"]
    operationId: Id
    subjectType: Subject
    attempt: Attempt
    submissionId: Id
    work: dict[Id, str] = Field(repr=False)
    attachmentIds: list[Id]
    evaluationRef: Id = Field(repr=False)


class Observation(Record):
    criterionId: Id
    revision: Version
    part: Id
    level: Literal["unobserved", "incorrect", "partial", "complete"]
    reason: str = Field(min_length=1)
    uncertain: bool
    assistance: list[Id]
    reasonCode: Id | None = None

    @model_serializer(mode="wrap")
    def serialize_reason_code(self, handler):
        data = handler(self)
        if data.get("reasonCode") is None:
            data.pop("reasonCode", None)
        return data


class Result(Binding):
    schemaVersion: Literal["2"]
    operationId: Id
    submissionId: Id
    state: Literal["confirmed", "unknown", "rejected", "requires_review"]
    observations: list[Observation]
    reason: str

    def verify(self, command: Command):
        for key in (*Binding.model_fields, "operationId", "submissionId"):
            if getattr(self, key) != getattr(command, key):
                raise ValueError("wrong binding or submission")
        expected = {c.criterionId: c for c in command.attempt.criteria}
        seen = set()
        for item in self.observations:
            criterion = expected.get(item.criterionId)
            if (
                criterion is None
                or item.criterionId in seen
                or criterion.revision != item.revision
                or item.assistance != criterion.assistance
                or (item.uncertain and self.state == "confirmed")
            ):
                raise ValueError("inconsistent observation")
            seen.add(item.criterionId)
        if self.state == "confirmed" and seen != expected.keys():
            raise ValueError("incomplete mapping")


class SubjectExecutor(Protocol):
    def execute(self, command: Command) -> Result: ...


class Method(Record):
    methodId: Id
    revision: Version
    phase: Id
    remaining: Count
    trainingConsent: bool


class Delivery(Record):
    deliveryId: Id
    attemptId: Id
    resourceId: Id
    revision: Version
    kind: Id
    state: Literal["pending", "interrupted", "delivered", "revoked"]
    helpedCriteria: list[Id]


class Decision(Record):
    submissionId: Id
    attemptId: Id
    revision: Version
    status: Literal["current", "superseded", "revoked", "disputed"]
    evidenceIds: list[Id]
    reasonCode: Id
    observations: list[Observation]


class Pending(Record):
    operationId: Id
    stepId: Id
    state: Literal["queued", "sent", "unknown", "review"]


class SnapshotAttempt(Attempt):
    # An open question may have no saved work. Commands always require a revision.
    workRevision: Count
    family: Id | None = None
    submissionId: Id | None = None
    submittedRevision: Version | None = None
    clarifies: Id | None = None
    exposure: Id | None = None
    methodId: Id | None = None
    methodRevision: Version | None = None


class Snapshot(Binding):
    schemaVersion: Literal["2"]
    manifestDigest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    lastSeq: Count
    materials: dict[Id, Version]
    goals: list[Id]
    lessonOrder: list[Id]
    currentStep: Id | None
    stage: Id
    prompt: Id | None = None
    resumeStage: Id | None = None
    outcome: Id | None = None
    paused: bool
    method: Method | None
    attempts: list[SnapshotAttempt]
    currentAttempt: Id | None
    skipped: list[Id]
    deliveries: list[Delivery]
    decisions: list[Decision]
    due: dict[Id, str]
    operations: list[Pending]

    @model_validator(mode="after")
    def references(self) -> Self:
        attempts = {a.attemptId: a for a in self.attempts}
        if len(attempts) != len(self.attempts):
            raise ValueError("duplicate attempt")
        if self.currentAttempt is not None and (
            self.currentAttempt not in attempts
            or attempts[self.currentAttempt].stepId != self.currentStep
        ):
            raise ValueError("unmapped active step")
        for attempt in self.attempts:
            for ref in (attempt.exposure, attempt.clarifies):
                if ref is not None and (
                    ref not in attempts or attempts[ref].stepId != attempt.stepId
                ):
                    raise ValueError("unmapped clarification")
        if any(i not in attempts for i in self.skipped) or any(
            item.attemptId not in attempts
            for item in [*self.deliveries, *self.decisions]
        ):
            raise ValueError("unmapped history")
        return self


class MasterySnapshot(Record):
    """Private transfer envelope. Courses retains the authoritative work records."""

    schemaVersion: Literal["3"]
    scope: Scope
    generation: Version
    stateVersion: Count
    editionId: Id
    manifestDigest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    lastSeq: Count
    course: dict[str, JsonValue]
    action: dict[str, JsonValue]
    providerState: dict[str, JsonValue]
