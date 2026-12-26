"""Public, versioned lesson presentation and work contracts."""

from typing import Annotated, Literal

from pydantic import Field

from .contracts import Receipt, ToolCapability
from .port import Count, Id, Record, Version


class LessonRowSelection(Record):
    kind: Literal["row"]
    rowId: Id


class LessonTimeSelection(Record):
    kind: Literal["time"]
    time: float = Field(ge=0)


class LessonIntervalSelection(Record):
    kind: Literal["interval"]
    start: float = Field(ge=0)
    end: float = Field(ge=0)


Selection = Annotated[
    LessonRowSelection | LessonTimeSelection | LessonIntervalSelection,
    Field(discriminator="kind"),
]


class LessonSeek(Record):
    type: Literal["seek"]
    time: float = Field(ge=0)


class LessonStep(Record):
    type: Literal["step"]
    direction: Literal[-1, 1]


class LessonPlayback(Record):
    type: Literal["play", "pause"]


class LessonViewOperation(Record):
    type: Literal["view"]
    view: Literal["text", "ruler", "coordinate", "distance"]


class LessonSelectOperation(Record):
    type: Literal["select"]
    selection: Selection | None


class LessonControlOperation(Record):
    type: Literal["control"]
    owner: Literal["learner", "teacher"]


class LessonRateOperation(Record):
    type: Literal["rate"]
    rate: Literal[0.5, 1]


class LessonMotionOperation(Record):
    type: Literal["motion"]
    reduced: bool


Operation = Annotated[
    LessonSeek
    | LessonStep
    | LessonPlayback
    | LessonViewOperation
    | LessonSelectOperation
    | LessonControlOperation
    | LessonRateOperation
    | LessonMotionOperation,
    Field(discriminator="type"),
]


class LessonCapabilities(Record):
    motion: bool = False


class LessonSpaceOpen(Record):
    resourceId: Id
    resourceVersion: str
    capabilities: LessonCapabilities


class LessonSpaceChange(Record):
    operation: Operation


class LessonObservation(Record):
    kind: Literal["shown", "played", "interrupted", "control"]
    view: Literal["text", "ruler", "coordinate", "distance"]
    position: float | None
    selection: Selection | None
    rowIds: list[Id] = Field(default_factory=list, max_length=500)
    mediaTime: float | None = None
    speechOffset: float | None = None


class LessonSpaceObserve(Record):
    receipt: LessonObservation


class LessonWorkOrigin(Record):
    source: Literal["voice_transcript", "edited_transcript"]
    transcriptId: Id


class LessonWork(Record):
    entries: dict[Id, str] = Field(default_factory=dict, max_length=100)
    selections: list[Selection] = Field(default_factory=list, max_length=100)
    provenance: dict[Id, LessonWorkOrigin] = Field(default_factory=dict, max_length=100)


class LessonSpaceWork(Record):
    work: LessonWork


class LessonSpaceSubmit(Record):
    criterionParts: dict[Id, Id] | None = None
    toolCapabilities: list[ToolCapability] | None = None
    workRevision: Version
    generation: Version
    actionId: Id
    questionId: Id
    baseRevision: Count
    source: Literal["text", "voice_transcript", "edited_transcript"] = "text"
    transcriptId: Id | None = None


class LessonRow(Record):
    id: Id
    text: str


class LessonPoint(Record):
    time: float
    position: float


class LessonResource(Record):
    id: Id
    version: str
    kind: Literal["text", "ruler", "graph"]
    rows: list[LessonRow] | None = None
    points: list[LessonPoint] | None = None
    views: list[Literal["coordinate", "distance"]] | None = None


class LessonSpaceView(Record):
    id: Id
    revision: Version
    resourceId: Id
    resourceVersion: str
    kind: Literal["text", "ruler", "graph"]
    view: Literal["text", "ruler", "coordinate", "distance"]
    position: float | None
    selection: Selection | None
    controller: Literal["learner", "teacher"]
    workRevision: Version
    work: LessonWork
    playing: bool
    rate: float
    reducedMotion: bool
    startedAt: float | None
    serverTime: float
    resource: LessonResource


class LessonMeetingAction(Record):
    generation: Version
    meetingId: Id


class LessonMeetingTeacherChange(LessonMeetingAction):
    teacherId: Id


class LessonMeetingView(Record):
    id: Id
    status: Literal["open", "closed"]
    revision: Version
    generation: Version


class MeetingCriterionReview(Record):
    criterionId: Id
    title: str
    criterionRevision: Version
    decisionRevision: Version | None
    level: Literal["unobserved", "incorrect", "partial", "complete"] | None
    numericValue: str | None = None
    unitRequired: bool = False
    status: Literal["pending", "training", "confirmed", "needs_fresh", "uncertain",
                    "revoked", "disputed", "superseded"]
    reason: str | None
    nextStep: str | None


class MeetingSubmissionReview(Record):
    submissionId: Id
    attemptId: Id
    workRevision: Version
    status: Literal["queued", "processing", "unknown", "review", "complete"]
    canRetry: bool = False
    nativeVerdict: Literal["correct", "incorrect", "partial"] | None = None
    criteria: list[MeetingCriterionReview]


class MeetingReviewView(Record):
    meetingId: Id
    revision: Version
    status: Literal["queued", "unknown", "review", "complete"]
    pending: list[Literal["queued", "sent", "unknown", "review"]]
    submissions: list[MeetingSubmissionReview]


class MeetingReviewIndex(Record):
    meetingIds: list[Id]


class MeetingReviewRetry(Record):
    submissionId: Id


class MasteryTransferRequest(Record):
    target: Literal["deeptutor", "portable"]
    rollbackOf: Id | None = None


class MasteryTransferMove(Record):
    action: Literal["commit", "cancel"]


class MasteryTransferReport(Record):
    delta: bool
    verified: bool = False
    switchActionVersion: Count | None = None
    inheritedActionId: Id | None = None
    inheritedActionVersion: Count | None = None
    inheritedPresentations: list[Id] = Field(default_factory=list)


class MasteryTransferView(Record):
    id: Id
    requestKey: str
    revision: Version
    source: Literal["deeptutor", "portable"]
    target: Literal["deeptutor", "portable"]
    generation: Version
    status: Literal["frozen", "prepared", "paused", "switched", "cancelled"]
    checksum: str | None
    report: MasteryTransferReport


class MasteryTransferIndex(Record):
    canTransfer: bool
    version: Count
    transfers: list[MasteryTransferView]


ROUTES = {
    "masteryTransfers": ("/enrollments/{id}/mastery/transfers", None, MasteryTransferIndex),
    "masteryTransferPrepare": (
        "/enrollments/{id}/mastery/transfers", MasteryTransferRequest, MasteryTransferView,
    ),
    "masteryTransferView": (
        "/enrollments/{id}/mastery/transfers/{transferId}", None, MasteryTransferView,
    ),
    "masteryTransferMove": (
        "/enrollments/{id}/mastery/transfers/{transferId}/move", MasteryTransferMove, MasteryTransferView,
    ),
    "meetingReviews": ("/enrollments/{id}/meetings", None, MeetingReviewIndex),
    "meetingReview": (
        "/enrollments/{id}/meetings/{meetingId}/review", None, MeetingReviewView,
    ),
    "meetingReviewRetry": (
        "/enrollments/{id}/meetings/{meetingId}/review/retry", MeetingReviewRetry, Receipt,
    ),
    "lessonMeetingView": ("/enrollments/{id}/mastery/meeting", None, LessonMeetingView),
    "lessonMeetingClose": (
        "/enrollments/{id}/mastery/meeting/close",
        LessonMeetingAction,
        Receipt,
    ),
    "lessonMeetingResume": (
        "/enrollments/{id}/mastery/meeting/resume",
        LessonMeetingAction,
        Receipt,
    ),
    "lessonMeetingChangeTeacher": (
        "/enrollments/{id}/mastery/meeting/change-teacher",
        LessonMeetingTeacherChange,
        Receipt,
    ),
    "lessonSpaceOpen": (
        "/enrollments/{id}/mastery/lesson-spaces",
        LessonSpaceOpen,
        Receipt,
    ),
    "lessonSpaceView": (
        "/enrollments/{id}/mastery/lesson-spaces/{spaceId}",
        None,
        LessonSpaceView,
    ),
    "lessonSpaceChange": (
        "/enrollments/{id}/mastery/lesson-spaces/{spaceId}/change",
        LessonSpaceChange,
        Receipt,
    ),
    "lessonSpaceObserve": (
        "/enrollments/{id}/mastery/lesson-spaces/{spaceId}/observe",
        LessonSpaceObserve,
        Receipt,
    ),
    "lessonSpaceWork": (
        "/enrollments/{id}/mastery/lesson-spaces/{spaceId}/work",
        LessonSpaceWork,
        Receipt,
    ),
    "lessonSpaceSubmit": (
        "/enrollments/{id}/mastery/lesson-spaces/{spaceId}/submit",
        LessonSpaceSubmit,
        Receipt,
    ),
}
