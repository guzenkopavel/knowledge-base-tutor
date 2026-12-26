"""Private intent and mastery voice routes."""

from .contracts import VoiceGrant
from .voice_mastery_contracts import CourseVoiceDraft, VoiceIntentCall, VoiceMasteryCall

ROUTES = {
    "intentVoiceCall": ("/intents/{id}/voice-call", VoiceIntentCall, VoiceGrant),
    "intentVoiceDraft": ("/intents/{id}/voice-draft", None, CourseVoiceDraft),
    "masteryVoiceCall": ("/enrollments/{id}/mastery/voice-call", VoiceMasteryCall, VoiceGrant),
    "masteryVoiceDraft": ("/enrollments/{id}/mastery/voice-draft", None, CourseVoiceDraft),
}
