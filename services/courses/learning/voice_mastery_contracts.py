"""Voice capture requests for the private intent and mastery surfaces."""
from typing import Literal

from .contracts import Text
from .port import Count, Id, Record, Version


class VoiceMasteryCall(Record):
    generation: Version
    purpose: Literal["answer", "reply", "message", "help"]
    actionId: Id | None = None
    questionId: Id | None = None
    consent: Literal[True]


class VoiceIntentCall(Record):
    consent: Literal[True]


class CourseVoiceTranscript(Record):
    id: Id
    callId: Id
    turnId: Id
    inputRev: Count
    text: Text
    uncertain: bool
    purpose: Literal["answer", "reply", "message", "help", "intent"]
    generation: Version | None = None
    version: Count
    actionId: Id | None = None
    questionId: Id | None = None
    suggestedText: Text | None = None
    suggestedPartId: Id | None = None


class CourseVoiceDraft(Record):
    draft: CourseVoiceTranscript | None
