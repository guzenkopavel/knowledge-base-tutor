"""Closed HTTP projections for Learning Core. Existing Courses cookies establish scope."""

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, TypeAdapter, ValidationError

from ..contracts import Failure
from .port import Count, Id, Mode, Record, Subject, Version
from .progress import Progress
from .profiles import Settings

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


class Teacher(Record):
    id: Id
    name: Text


class Catalog(Record):
    teachers: list[Teacher]
    version: Count
    courses: list[Choice]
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


class Appeal(Record):
    submissionId: Id
    decisionRevision: Version
    criterionId: Id
    reason: Text


class Review(Appeal):
    correctedLevel: Literal["complete", "incorrect", "partial", "unobserved"] | None = (
        None
    )
    resolution: Literal["uphold", "revoke", "reassess"]


class Confirmation(Record):
    criterionId: Id
    submissionId: Id
    decisionRevision: Version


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
    recommendation: str | None
    resolution: Id | None
    levelProposed: Id | None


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


class DraftReport(Report):
    digest: Annotated[str, Field(pattern="^[a-f0-9]{64}$")]
    publishable: bool


class PlannedItem(Choice):
    start: str | None
    due: str | None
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


class Transcript(Record):
    text: Text
    uncertain: bool
    turnId: Id


class VoiceDraft(Record):
    draft: Transcript | None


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
    "publish": ("/publications", Publish, Receipt),
    "enroll": ("/enrollments", Enroll, Receipt),
    "operation": ("/operations/{key}", None, Receipt),
    "lesson": ("/enrollments/{id}/lesson", None, Lesson),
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
        return adapter(model).validate_python(data).model_dump(mode="json")
    except ValidationError as exc:
        raise Failure(
            422,
            "invalid_input",
            fields=[str(e["loc"][0]) for e in exc.errors() if e["loc"]],
        ) from None
