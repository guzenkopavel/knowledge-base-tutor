"""Authorization and budget boundary for the private Mastery runtime."""
import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field

LOCAL_TOOLS = frozenset({
    "mastery_quiz", "mastery_grade", "mastery_assess", "mastery_status",
    "mastery_skip_question", "ask_user", "mastery_build", "mastery_revise",
})


class GuardDenied(RuntimeError):
    """The requested stage is no longer authorized."""


@dataclass(frozen=True)
class SourceFragment:
    collection_id: str
    object_id: str
    revision: str
    fragment_id: str
    role: str
    text: str = field(repr=False)
    sha256: str

    @property
    def key(self):
        return hashlib.sha256(json.dumps(
            [self.collection_id, self.object_id, self.revision, self.fragment_id, self.role],
            sort_keys=True).encode()).hexdigest()

    def validate(self, *, content=True):
        if (not all((self.collection_id, self.object_id, self.revision, self.fragment_id))
            or self.role not in {"explain", "practice", "author"}
            or len(self.sha256) != 64 or any(c not in "0123456789abcdef" for c in self.sha256)
            or content and hashlib.sha256(self.text.encode()).hexdigest() != self.sha256):
            raise GuardDenied("invalid_source_fragment")


@dataclass(frozen=True)
class LessonGuard:
    scope: tuple[str, str, str]
    generation: int | str
    sources: tuple[SourceFragment, ...]
    tools: frozenset[str]
    purpose: str
    max_output_tokens: int
    max_input_bytes: int
    authorize: Callable = field(repr=False, compare=False)
    reserve: Callable = field(repr=False, compare=False)
    settle: Callable = field(repr=False, compare=False)
    selected: tuple[str, ...] = ()
    retained: tuple[str, ...] = ()
    tool_options: Callable | None = field(default=None, repr=False, compare=False)
    lesson_tools: Callable | None = field(default=None, repr=False, compare=False)
    grade_max_output_tokens: int | None = None

    @property
    def active_sources(self):
        keys = set(self.selected) | set(self.retained)
        return tuple(source for source in self.sources if source.key in keys)

    def identity(self):
        refs = [(s.collection_id, s.object_id, s.revision, s.fragment_id, s.role, s.sha256)
                for s in self.sources]
        identity = [self.scope, self.generation, refs, sorted(self.tools), self.purpose,
                    self.max_output_tokens, self.max_input_bytes]
        if self.lesson_tools is not None:
            identity.append("lesson_tools.v1")
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def check(self, binding, stage):
        if (len(self.scope) != 3 or not all(self.scope) or not self.generation
            or self.purpose not in {"study", "authoring", "intent"} or not self.tools <= LOCAL_TOOLS
            or not 1 <= self.max_output_tokens <= 8192 or not 1 <= self.max_input_bytes <= 4 * 1024 * 1024):
            raise GuardDenied("invalid_lesson_guard")
        if self.grade_max_output_tokens is not None and (
            type(self.grade_max_output_tokens) is not int or not 1 <= self.grade_max_output_tokens <= 8192
        ):
            raise GuardDenied("invalid_lesson_guard")
        if self.purpose == "study" and self.tools & {"mastery_build", "mastery_revise"}:
            raise GuardDenied("authoring_tool_in_study")
        if self.purpose == "intent" and self.tools:
            raise GuardDenied("intent_tools_denied")
        if self.lesson_tools is not None and (self.purpose != "study" or not callable(self.lesson_tools)):
            raise GuardDenied("lesson_tools_not_authorized")
        keys = {source.key for source in self.sources}
        if len(keys) != len(self.sources) or not (set(self.selected) | set(self.retained)) <= keys:
            raise GuardDenied("invalid_source_selection")
        for source in self.sources:
            source.validate(content=source in self.active_sources)
            if (self.purpose == "study" and source.role not in {"explain", "practice"}
                or self.purpose in {"authoring", "intent"} and source.role != "author"):
                raise GuardDenied("source_role_mismatch")
        try:
            allowed = self.authorize(binding, stage, self)
        except Exception as exc:
            raise GuardDenied("authorization_unavailable") from exc
        if allowed is not True:
            raise GuardDenied("lesson_access_denied")

    def grade_output_limit(self):
        """A bounded allowance for the native semantic verdict only."""
        return self.grade_max_output_tokens or self.max_output_tokens

    def begin(self, binding, operation, body, *, grade=False):
        self.check(binding, "model")
        raw = json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
        size = len(raw)
        if size > self.max_input_bytes:
            raise GuardDenied("model_input_limit")
        if not operation:
            raise GuardDenied("model_operation_required")
        request = hashlib.sha256(
            json.dumps([self.identity(), binding, operation], sort_keys=True).encode() + raw
        ).hexdigest()
        # Reserve an upper bound in tokens. The UTF-8 byte count includes all
        # serialized input, including tool schemas and source fragments.
        limit = self.grade_output_limit() if grade else self.max_output_tokens
        if grade:
            requested = body.get("max_tokens")
            if type(requested) is not int or not 1 <= requested <= limit:
                raise GuardDenied("invalid_model_limit")
            limit = requested
        amount = size + limit
        try:
            allowed = self.reserve(binding, request, amount)
        except GuardDenied:
            raise
        except Exception as exc:
            raise GuardDenied("budget_unavailable") from exc
        if allowed is not True:
            raise GuardDenied("budget_exhausted")
        return request

    def finish(self, binding, request, usage):
        # A None usage must keep the durable reservation until reconciliation.
        self.settle(binding, request, usage)
        self.check(binding, "model_delivery")

    def context(self):
        return [{"collection_id": s.collection_id, "object_id": s.object_id,
                 "revision": s.revision, "fragment_id": s.fragment_id,
                 "role": s.role, "text": s.text} for s in self.sources if s.key in self.selected]
