"""Public projections for intent conversations and personal decisions."""

from typing import Literal

from pydantic import Field

from .contracts import MaterialReadiness, Preview, Receipt, Speech, Text, Window
from .port import Count, Id, Record, Version


class Reference(Record):
    id: Id
    revision: Version


class School(Record):
    territory: Text
    year: Text
    subject: Text
    curriculum: Reference | None = None


class Languages(Record):
    explanation: Id
    answer: Id
    reading: list[Id] = Field(max_length=20)
    audio: list[Id] = Field(max_length=20)


class IntentInput(Preview):
    sourceEditionId: Id | None = None
    profile: Reference | None = None
    school: School | None = None
    languages: Languages | None = None
    preparation: str = Field(default="", max_length=2000)
    context: str = Field(default="", max_length=2000)
    presentation: str = Field(default="", max_length=1000)
    sessionsPerWeek: Version | None = None
    weeklyMinutes: Version | None = None
    windows: list[Window] = Field(default_factory=list, max_length=100)
    deadline: str | None = Field(default=None, max_length=100)


class IntentTurn(Record):
    text: Text
    request: IntentInput | None = None
    source: Literal["text", "voice_transcript", "edited_transcript"] = "text"
    transcriptId: Id | None = None
    confirmUnchanged: bool = False


class Empty(Record):
    pass


class IntentMessage(Record):
    role: Literal["learner", "teacher"]
    text: str
    version: Version


class PreviewRef(Record):
    id: Id
    version: Version
    digest: str
    status: Literal["pending", "ready", "incomplete"]


class IntentView(Record):
    id: Id
    version: Version
    status: Literal["draft", "pending", "ready", "waiting_input", "unknown", "rejected"]
    messages: list[IntentMessage]
    request: IntentInput
    previews: list[PreviewRef]
    weeklyMinutes: Count | None = None
    sessionsPerWeek: Count | None = None
    windows: list[Window] = Field(default_factory=list)
    speeches: list[Speech] = Field(default_factory=list)


class GoalView(Record):
    id: Id
    title: str
    reason: str
    firstProbe: str
    availability: str
    prerequisites: list[Id]
    criteria: list[Id]
    required: bool
    sources: list[str] = Field(default_factory=list)


class IntentSchedule(Record):
    requiredMinutes: Count
    availableMinutes: Count
    missingMinutes: Count
    options: list[str]


class IntentPreview(PreviewRef):
    title: str
    minutes: Count
    windows: list[Window]
    reading: list[Id]
    listening: list[Id]
    goals: list[GoalView]
    gaps: list[str]
    comparison: list[str]
    schedule: IntentSchedule | None = None
    readiness: MaterialReadiness | None = None
    draftVersion: Count | None = None


class Select(Record):
    previewId: Id
    previewVersion: Version
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    teacherId: Id
    capabilities: list[Id]
    acceptCarryover: bool | None = None


class SelectionView(Record):
    status: Literal["none", "queued", "preparing", "unknown", "active", "rejected"]
    enrollmentId: Id | None = None
    selectionId: Id | None = None


class ChangeRequest(Record):
    targetEditionId: Id | None = None
    order: list[Id] | None = Field(default=None, max_length=100)
    removeGoals: list[Id] = Field(default_factory=list, max_length=100)
    addVisualGoals: list[Id] = Field(default_factory=list, max_length=100)
    replacements: dict[Id, Id] = Field(default_factory=dict, max_length=100)
    windows: list[Window] | None = Field(default=None, max_length=100)
    languages: Languages | None = None
    reason: Text


class ChangeDecision(Record):
    decision: Literal["accept", "keep", "reconcile"]
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")


class ChangeView(Record):
    id: Id
    version: Version
    digest: str
    status: Literal["preparing", "proposed", "accepted", "kept", "pending", "unknown", "applied", "rejected"]
    policy: Literal["fixed", "learner_consent"]
    outcomesChanged: bool
    needsReconciliation: bool = False
    before: list[str]
    after: list[str]
    preserved: list[str]
    remaining: list[str]
    reason: str


class ChangeGoal(Record):
    id: Id
    title: str
    prerequisites: list[Id]


class ChangeContext(Record):
    windows: list[Window] = Field(default_factory=list)
    languages: Languages | None = None


class Changes(Record):
    changes: list[ChangeView]
    candidates: list["ChangeOption"] = Field(default_factory=list)
    goals: list[ChangeGoal] = Field(default_factory=list)
    context: ChangeContext = Field(default_factory=ChangeContext)


class ChangeOption(Record):
    id: Id
    title: str
    digest: str
    removedGoals: list["GoalOption"] = Field(default_factory=list)
    addedGoals: list["GoalOption"] = Field(default_factory=list)


class GoalOption(Record):
    id: Id
    title: str


Changes.model_rebuild()


class SchoolOption(Record):
    curriculum: Reference
    system: str
    territories: list[str]
    source: str
    subject: str
    coverage: str
    profile: Reference
    status: str
    stage: str | None
    years: list[str]
    due: str | None
    recommended: str | None
    sourceEditionId: Id | None = None


class SchoolOptions(Record):
    options: list[SchoolOption]
    needsChoice: bool
    general: Reference | None


ROUTES = {
    "schoolOptions": ("/school-options/{territory}/{year}/{subject}", None, SchoolOptions),
    "intentCreate": ("/intents", IntentInput, Receipt),
    "intentVoiceInit": ("/intents/voice-init", IntentInput, Receipt),
    "intentView": ("/intents/{id}", None, IntentView),
    "intentTurn": ("/intents/{id}/turns", IntentTurn, Receipt),
    "intentPreview": ("/intents/{id}/previews", Empty, Receipt),
    "intentPreviewView": ("/intents/{id}/previews/{previewId}", None, IntentPreview),
    "intentSelect": ("/intents/{id}/select", Select, Receipt),
    "intentSelection": ("/intents/{id}/selection", None, SelectionView),
    "changePropose": ("/enrollments/{id}/changes", ChangeRequest, Receipt),
    "changeList": ("/enrollments/{id}/changes", None, Changes),
    "changeDecide": ("/enrollments/{id}/changes/{changeId}/decision", ChangeDecision, Receipt),
}
