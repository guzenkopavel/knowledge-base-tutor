"""Public explanation reports and their assigned review decisions."""

from typing import Literal

from pydantic import Field

from .contracts import Receipt
from .port import Id, Record, Version

Category = Literal["fact", "delivery", "recognition", "insufficient", "other"]


class ExplanationReportInput(Record):
    messageId: Id
    category: Category
    reason: str = Field(min_length=1, max_length=4096)


class ExplanationResolveInput(Record):
    resolution: Literal["correct", "dismiss"]
    correction: str = Field(default="", max_length=4096)
    reason: str = Field(min_length=1, max_length=4096)


class ExplanationTarget(Record):
    id: Id
    text: str


class ExplanationReport(Record):
    id: Id
    messageId: Id
    category: Category
    reason: str
    status: Literal["pending", "correct", "dismiss"]
    revision: Version
    correction: str | None
    resolutionReason: str | None


class ExplanationReports(Record):
    version: Version
    targets: list[ExplanationTarget]
    reports: list[ExplanationReport]


class AssignedExplanationReport(ExplanationReport):
    enrollmentId: Id


class ExplanationReviews(Record):
    reports: list[AssignedExplanationReport]


ROUTES = {
    "explanationReports": ("/enrollments/{id}/explanation-reports", None, ExplanationReports),
    "explanationReport": ("/enrollments/{id}/explanation-reports", ExplanationReportInput, Receipt),
    "explanationReviews": ("/explanation-reviews", None, ExplanationReviews),
    "explanationResolve": ("/explanation-reviews/{reportId}/resolve", ExplanationResolveInput, Receipt),
}
