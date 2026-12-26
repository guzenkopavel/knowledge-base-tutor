"""Closed HTTP projections for Learning Core. Existing Courses cookies establish scope."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from ..contracts import Failure
from .port import Count, Id, Mode, Record, Subject, Version
from .profiles import Settings
from .progress import Progress

Text = Annotated[str, Field(min_length=1, max_length=16000)]
Action = Literal[
    "start",
    "next",
    "pause",
    "resume",
    "hint",
    "example",
    "training",
    "changeTeacher",
    "clarify",
    "skip",
    "repeat",
    "defend",
    "homework",
    "save",
    "submit",
    "appeal",
    "portfolio",
    "review",
    "explain",
]
State = Literal[
    "queued", "confirmed", "unknown", "rejected", "requires_review", "waiting"
]


class Error(Record):
    code: Literal[
        "invalid_input",
        "session_expired",
        "action_denied",
        "unavailable",
        "version_conflict",
        "key_conflict",
        "capability_missing",
        "incomplete_mapping",
        "dependency_unavailable",
        "paused",
    ]
    fields: list[str] = Field(default_factory=list)


class Capabilities(Record):
    schemaVersion: Literal["2"]
    subjects: list[Subject]
    features: list[Id]
    writable: bool


class Choice(Record):
    id: Id
    title: Text
    description: str
    minutes: Count
    requiredCapabilities: list[Id]


class CourseChoice(Choice):
    canPrepare: bool = True


class Teacher(Record):
    id: Id
    name: Text


class Catalog(Record):
    teachers: list[Teacher]
    version: Count
    courses: list[CourseChoice]
    enrollments: list[Choice]


class Window(Record):
    start: Text
    minutes: Version


class Template(Record):
    kind: Literal["template"]
    editionId: Id


class Import(Record):
    kind: Literal["import"]
    useApprovedAssessment: bool = False
    sourceId: Id
    revision: Version


class Request(Record):
    kind: Literal["request"]
    goal: Text
    platform: Text
    deadline: Text
    windows: list[Window]
    reading: list[Id]
    listening: list[Id]
    answer: Id


class Preview(Record):
    course: Id
    origin: Template | Import | Request


class Publish(Record):
    draftId: Id
    digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]


class Enroll(Record):
    editionId: Id
    teacherId: Id
    capabilities: list[Id]
    previousEnrollmentId: Id | None = None


class Active(Record):
    generation: Version
    attemptId: Id


class Intervention(Active):
    action: Literal[
        "start",
        "next",
        "pause",
        "resume",
        "hint",
        "example",
        "training",
        "changeTeacher",
        "clarify",
        "skip",
        "repeat",
        "defend",
        "homework",
        "explain",
    ]
    selection: Id | None = None
    message: Text | None = None


class Attachment(Record):
    name: Id
    text: Text


class Draft(Active):
    baseRevision: Count
    parts: dict[Id, str]
    attachments: list[Attachment]
    input: Literal["text", "dictation", "edited_transcript"]
    confirmed: bool
    acceptedEditIds: list[Id]


class Submission(Active):
    workRevision: Version
    attachmentIds: list[Id]


class DecisionTarget(Record):
    submissionId: Id
    decisionRevision: Version
    criterionId: Id
    reason: Text


class Clarification(Record):
    text: Annotated[str, Field(min_length=1, max_length=4000)]
    confirmed: Literal[True]


class Appeal(DecisionTarget):
    clarification: Clarification | None = None


class Review(DecisionTarget):
    correctedLevel: Literal["complete", "incorrect", "partial", "unobserved"] | None = (
        None
    )
    resolution: Literal["uphold", "revoke", "reassess"]


class Confirmation(Record):
    criterionId: Id
    submissionId: Id
    decisionRevision: Version


class DecisionHistory(Record):
    revision: Version
    status: Id
    level: Id
    reason: str
    created: Text


class WorkPart(Record):
    id: Id
    label: str
    text: str
    author: Literal["learner", "teacher"]
    authorId: Id
    editId: Id | None


class Conclusion(Record):
    criterionId: Id
    part: Id
    text: str
    assisted: list[Id]
    collaborative: bool
    status: Id
    revision: Version
    level: Id
    reason: str
    request: str | None
    clarification: str | None = None
    canClarify: bool = False
    recommendation: str | None
    resolution: Id | None
    levelProposed: Id | None
    history: list[DecisionHistory] = Field(default_factory=list)


class SavedWork(Record):
    enrollmentId: Id
    version: Version
    submissionId: Id
    variant: Id
    workRevision: Version
    included: bool
    input: Id
    attachments: list[Attachment]
    decisions: list[Conclusion]
    parts: list[WorkPart] = Field(default_factory=list)
    nativeVerdict: Literal["correct", "incorrect", "partial"] | None = None


class Records(Record):
    reviewer: bool
    items: list[SavedWork]


class Portfolio(Record):
    submissionId: Id
    decisionRevision: Version
    include: bool


class PlanWindow(Window):
    modes: list[Literal["voice", "screen"]] = Field(
        default_factory=lambda: ["screen"], min_length=1, max_length=2
    )


class PlanChange(Record):
    windows: list[PlanWindow] = Field(max_length=60)
    timezone: Text
    dailyLimit: Count
    postponed: list[Id]


class Receipt(Record):
    key: Id
    operationId: Id
    version: Count
    state: State
    resourceId: Id | None
    revision: Count | None
    actions: list[Action]


class Feedback(Record):
    criterionId: Id
    revision: Version
    status: Literal[
        "unobserved",
        "incorrect",
        "partial",
        "complete",
        "pending",
        "revoked",
        "disputed",
    ]
    part: Id
    reason: str
    assistance: list[Id]


class Work(Record):
    attachments: list[Attachment] = Field(default_factory=list)
    revision: Count
    parts: dict[Id, str]
    attachmentIds: list[Id]
    confirmed: bool


class Material(Record):
    id: Id
    title: Text
    format: Id
    language: Id
    role: Id
    reason: str


class Note(Record):
    placement: Id
    position: Count
    kind: Literal["note", "bookmark", "explanation", "revision"]
    text: str = Field(max_length=4096)


class Selection(Active):
    part: Id
    attachments: list[Id]


class Edit(Record):
    id: Id
    part: Id
    base: Version
    proposal: Text
    conflict: bool


class Reading(Record):
    id: Id
    enrollmentId: Id
    title: Text
    version: Version
    placement: Id
    notes: list[Note]


class Shelf(Record):
    items: list[Reading]


class Lesson(Active):
    criteria: dict[Id, str]
    course: Id
    view: Id
    variant: Id
    notes: list[Note]
    method: Text
    stepNumber: Version
    totalSteps: Version
    version: Count
    enrollmentId: Id
    stepId: Id
    subjectType: Subject
    mode: Mode
    title: Text
    prompt: str
    instructions: list[str]
    teacherId: Id
    phase: Id
    remaining: Count
    actions: list[Action]
    materials: list[Material]
    assistance: dict[Id, list[Id]]
    work: Work | None
    submissionId: Id | None
    decisionRevision: Version | None
    feedback: list[Feedback]
    coordinates: list[list[float]] = Field(default_factory=list)


class Report(Record):
    version: Count
    title: Text
    summary: list[str]
    items: list[Choice]
    gaps: list[str]
    actions: list[Action]


class MaterialBlock(Record):
    id: Id
    title: Text
    status: Literal["ready", "incomplete", "failed", "pending"]
    required: bool
    reason: str
    retryable: bool


class MaterialReadiness(Record):
    blocks: list[MaterialBlock]


class RetryDraft(Record):
    blockId: Id


class DraftReport(Report):
    digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    publishable: bool
    readiness: MaterialReadiness | None = None


class PlannedItem(Choice):
    start: str | None
    due: str | None
    decisionExpiresAt: str | None = None
    nativeReviewAt: str | None = None
    nativeReviewIds: list[Id] = Field(default_factory=list)
    deadlineAt: str | None = None
    source: str
    state: Literal[
        "assigned", "draft", "waiting", "correction", "complete", "review", "lesson"
    ]
    enrollmentIds: list[Id]
    decisions: list[Id]
    reason: str
    step: Id
    submissionId: Id | None


class Schedule(PlanChange):
    version: Count
    available: Count
    scheduled: Count
    deficit: Count
    rest: list[str]
    items: list[PlannedItem]
    conflicts: list[str]


class Content(Record):
    format: Id
    content: str
    nextOffset: Count | None


class VoiceRequest(Active):
    consent: Literal[True]


class VoiceGrant(Record):
    callId: Id
    ticket: Id
    url: Text
    expiresAt: Text


class Speech(Record):
    deliveryId: Id
    contentRev: Id
    text: str


class Transcript(Record):
    text: Text
    uncertain: bool
    turnId: Id


class VoiceDraft(Record):
    draft: Transcript | None


class LessonSpaceAddress(Record):
    id: Id
    revision: Version


ToolCapability = Literal[
    "manual-frames",
    "numeric-position",
    "static-plot",
    "input.interval",
    "input.event",
    "text-view",
    "input.text",
    "case.view",
    "motion.time",
]


class MasteryTurn(Record):
    generation: Version
    actionId: Id | None = None
    purpose: Literal["message", "text_answer", "answer", "reply", "help", "diagnostic", "example_task"]
    text: str = Field(max_length=16000)
    questionId: Id | None = None
    baseRevision: Count | None = None
    useDraft: bool = False
    answers: dict[Id, Text] = Field(default_factory=dict, max_length=100)
    criterionParts: dict[Id, Id] | None = None
    criterionAnswers: dict[Id, Text] = Field(default_factory=dict, max_length=100)
    source: Literal["text", "voice_transcript", "edited_transcript"] = "text"
    transcriptId: Id | None = None
    lessonSpace: LessonSpaceAddress | None = None
    toolCapabilities: list[ToolCapability] | None = None


class MasteryObserve(Record):
    generation: Version
    actionId: Id
    deliveryId: Id
    sequence: Count
    channel: Literal["web", "voice"]
    kind: Literal["shown", "played", "interrupted", "stopped", "handoff"]
    fragmentId: Id | None = None
    from_: Count | None = Field(default=None, alias="from")
    to: Count | None = None


class MasteryTrainingConsent(Record):
    generation: Version
    actionId: Id
    decision: Literal["accept", "decline"]


class MasteryTrainingConsentView(Record):
    status: Literal["available", "accepted", "declined"]
    actionId: Id
    generation: Version
    version: Count


class PresentationTransfer(Record):
    presentationId: Id
    presentationVersion: Id
    revision: Version
    partId: Id


class SavedPresentationTransfer(PresentationTransfer):
    id: Id
    label: str


class MasteryDraftOrigin(Record):
    source: Literal["voice_transcript", "edited_transcript"]
    transcriptId: Id


class MasteryDraft(Record):
    generation: Version
    actionId: Id
    questionId: Id
    baseRevision: Count
    text: str = Field(max_length=16000)
    answers: dict[Id, Text] = Field(default_factory=dict, max_length=100)
    criterionAnswers: dict[Id, Text] = Field(default_factory=dict, max_length=100)
    transfer: PresentationTransfer | None = None
    removeTransfers: list[Id] = Field(default_factory=list, max_length=100)
    source: Literal["text", "voice_transcript", "edited_transcript"] = "text"
    transcriptId: Id | None = None
    sourcePartId: Id | None = None


class MasteryRecover(Record):
    generation: Version
    restart: bool = False


class MasterySaved(Record):
    revision: Count
    text: str
    answers: dict[Id, str]
    criterionAnswers: dict[Id, str] = Field(default_factory=dict)
    transfers: list[SavedPresentationTransfer] = Field(default_factory=list)
    origins: dict[Id, MasteryDraftOrigin] = Field(default_factory=dict)


class MasteryPart(Record):
    id: Id
    prompt: str
    options: list[str] = Field(default_factory=list)
    multiSelect: bool = False
    allowFreeText: bool = True


class MasteryMessage(Record):
    id: Id
    text: str
    role: Literal["teacher", "learner"]
    actionId: Id | None


class GraphPoint(Record):
    time: float
    position: float


class MasteryVisual(Record):
    id: Id
    kind: Literal["distance-graph", "coordinate-graph"]
    points: list[GraphPoint]
    timeUnit: Literal["s"]
    positionUnit: Literal["m"]


class LessonResourceRef(Record):
    id: Id
    version: str
    kind: Literal["text", "ruler", "graph"]


class MasteryDelivery(Record):
    deliveryId: Id
    sequence: Count
    actionId: Id
    channel: Literal["web", "voice"]
    kind: Literal["shown", "played", "interrupted", "stopped", "handoff"]
    fragmentId: Id | None
    from_: Count | None = Field(alias="from")
    to: Count | None


Address = dict[str, str | float | list[float]]
Part = Literal["ruler", "position", "distance", "timeline", "before", "after"]


class TeacherMark(Record):
    id: Id
    kind: Literal["focus", "compare", "annotate"]
    addresses: list[Address]
    label: str | None = None


class PresentationControlState(Record):
    parts: list[Part] = Field(max_length=6)
    address: Address
    controller: Literal["learner", "teacher"]
    open: bool
    offerControl: bool
    teacherMarks: list[TeacherMark]
    selection: Address | None
    comparison: list[Address]
    position: float
    playing: bool
    rate: Literal[0.5, 1] = 1
    startedAt: float | None
    motion: bool
    deviceVersion: Version
    revision: Version
    serverTime: float


class PresentationSource(Record):
    id: Id
    revision: Version
    digest: str


class PresentationMotionData(Record):
    kind: Literal["motion.linear"]
    units: list[str]
    t: list[float]
    x: list[float]


class PresentationEvent(Record):
    id: Id
    time: str
    label: str


class PresentationCaseData(Record):
    kind: Literal["case.events"]
    timeBase: str
    events: list[PresentationEvent]


class PresentationPublic(Record):
    template: str
    source: PresentationSource
    mode: Literal["training", "assessment"]
    data: PresentationMotionData | PresentationCaseData
    tools: list[dict[str, str]]
    links: list[dict[str, str]]
    submission: list[str]
    capabilities: dict[str, list[str]]
    selection: dict[str, str | float] | None = None


class PresentationView(Record):
    canRequestExampleTask: bool = False
    sourceTitle: str | None = None
    id: Id
    status: Literal["queued", "shown", "interrupted", "unknown"]
    shownParts: list[Part]
    version: str
    actionId: Id
    requiredParts: list[Part]
    address: Address
    public: PresentationPublic
    revision: Version
    nextSequence: Count
    control: PresentationControlState
    consent: Literal["available", "accepted", "declined"] | None = None


class MasteryLastAction(Record):
    kind: Literal["turn", "help"]
    purpose: str
    status: Literal["queued", "sent", "unknown", "confirmed", "rejected", "review"]
    reason: Literal["native_failed_unchanged", "not_started", "diagnostic_scope_unavailable"] | None = None


class AssessmentCriterion(Record):
    id: Id
    title: Text
    unit: str | None = None


class MasteryView(Record):
    questionDeferred: bool = False
    canTransfer: bool = False
    canAskHelp: bool = False
    canStartDiagnostic: bool = False
    canAnswerText: bool = False
    diagnosticNotice: str | None = None
    assessmentCriteria: list[AssessmentCriterion] = Field(default_factory=list)
    generation: Version
    version: Count
    status: Literal[
        "pending", "ready", "waiting_input", "unknown", "rejected", "requires_review", "frozen"
    ]
    lastAction: MasteryLastAction | None = None
    actionId: Id | None
    questionId: Id | None
    prompt: str
    parts: list[MasteryPart]
    options: list[str]
    messages: list[MasteryMessage]
    delivery: list[MasteryDelivery]
    draft: MasterySaved | None
    recoveryDraft: MasterySaved | None = None
    recoverable: bool = False
    canReconcilePresentation: bool = False
    canRestartRejectedAnswer: bool = False
    blockedGoals: list[str] = Field(default_factory=list)
    speeches: list[Speech] = Field(default_factory=list)
    visuals: list[MasteryVisual] = Field(default_factory=list)
    lessonResources: list[LessonResourceRef] = Field(default_factory=list)
    presentations: list[PresentationView] = Field(default_factory=list)
    trainingConsent: MasteryTrainingConsentView | None = None


# Single source for gateway route bindings, generated OpenAPI and client types.
ROUTES = {
    "records": ("/records", None, Records),
    "confirmReview": ("/enrollments/{id}/confirm-review", Confirmation, Receipt),
    "shelf": ("/shelf", None, Shelf),
    "readAgain": ("/shelf/{id}/{placement}/{offset}", None, Content),
    "preferences": ("/preferences", None, Settings),
    "configure": ("/preferences", Settings, Receipt),
    "voiceCall": ("/enrollments/{id}/voice", VoiceRequest, VoiceGrant),
    "voiceDraft": ("/enrollments/{id}/voice", None, VoiceDraft),
    "capabilities": ("/capabilities", None, Capabilities),
    "catalog": ("/catalog", None, Catalog),
    "preview": ("/previews", Preview, Receipt),
    "draftReport": ("/previews/{id}", None, DraftReport),
    "retryDraft": ("/previews/{id}/retry", RetryDraft, Receipt),
    "publish": ("/publications", Publish, Receipt),
    "enroll": ("/enrollments", Enroll, Receipt),
    "operation": ("/operations/{key}", None, Receipt),
    "lesson": ("/enrollments/{id}/lesson", None, Lesson),
    "mastery": ("/enrollments/{id}/mastery", None, MasteryView),
    "masteryTurn": ("/enrollments/{id}/mastery/turn", MasteryTurn, Receipt),
    "masteryObserve": ("/enrollments/{id}/mastery/observe", MasteryObserve, Receipt),
    "masteryTrainingConsent": (
        "/enrollments/{id}/mastery/training-consent",
        MasteryTrainingConsent,
        Receipt,
    ),
    "masteryDraft": ("/enrollments/{id}/mastery/draft", MasteryDraft, Receipt),
    "masteryRecover": ("/enrollments/{id}/mastery/recover", MasteryRecover, Receipt),
    "material": ("/enrollments/{id}/materials/{materialId}/{offset}", None, Content),
    "note": ("/enrollments/{id}/notes", Note, Receipt),
    "share": ("/enrollments/{id}/selection", Selection, Receipt),
    "edit": ("/enrollments/{id}/edits/{editId}", None, Edit),
    "declineEdit": ("/enrollments/{id}/edits/{editId}/decline", Active, Receipt),
    "act": ("/enrollments/{id}/actions", Intervention, Receipt),
    "save": ("/enrollments/{id}/drafts", Draft, Receipt),
    "submit": ("/enrollments/{id}/submissions", Submission, Receipt),
    "appeal": ("/enrollments/{id}/appeals", Appeal, Receipt),
    "review": ("/enrollments/{id}/reviews", Review, Receipt),
    "portfolio": ("/enrollments/{id}/portfolio", Portfolio, Receipt),
    "progress": ("/progress", None, Progress),
    "plan": ("/plan", None, Schedule),
    "schedule": ("/plan", PlanChange, Receipt),
}


@lru_cache
def adapter(model):
    return TypeAdapter(model)


def checked(model, data):
    try:
        return (
            adapter(model).validate_python(data).model_dump(mode="json", by_alias=True)
        )
    except ValidationError as exc:
        raise Failure(
            422,
            "invalid_input",
            fields=[str(e["loc"][0]) for e in exc.errors() if e["loc"]],
        ) from None
