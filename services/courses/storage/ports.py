"""Transaction-scoped boundaries. Only the worker calls an external engine."""

from dataclasses import dataclass
from typing import Any, Protocol

Document = dict[str, Any]


@dataclass(frozen=True)
class Actor:
    app: str
    tenant: str
    subject: str
    grants: frozenset[str]
    revision: int

    @property
    def scope(self):
        return self.app, self.tenant

    @property
    def owner(self):
        return *self.scope, self.subject


class Catalog(Protocol):
    def edition(self, edition_id: str) -> Document: ...
    def material(self, edition_id: str, source: str) -> Document: ...


class Enrollments(Protocol):
    def load(self, enrollment_id: str, *, lock: bool = False) -> Document: ...
    def save(self, enrollment: Document, event: str, operation_id: str) -> None: ...


class Operations(Protocol):
    def lookup(self, key: str) -> Document | None: ...
    def enqueue(
        self, operation_id: str, enrollment: Document, action: str, payload: Document
    ) -> None: ...


class Repository(Catalog, Enrollments, Operations, Protocol):
    actor: Actor
