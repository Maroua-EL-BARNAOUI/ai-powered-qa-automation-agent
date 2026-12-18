from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from qa_agent.domain.catalog import Model, Name

Kind = Literal["document", "requirement", "test_case", "report"]
Category = Literal["application_defect", "test_script_issue", "environmental_issue", "undetermined"]


class SourceContent(Model):
    content: str | None = Field(default=None, min_length=1, max_length=64000)
    reference_id: UUID | None = None

    @model_validator(mode="after")
    def exactly_one(self):
        if (self.content is None) == (self.reference_id is None):
            raise ValueError("Provide text or a platform resource reference")
        if self.content is not None and not self.content.strip():
            raise ValueError("Document text is empty")
        return self


class SourceCreate(SourceContent):
    title: Name
    kind: Kind


class ApplicationLogInput(Model):
    source: Name
    request_ref: str | None = Field(default=None, max_length=128)
    text: str = Field(min_length=1, max_length=8000)


class AnalysisDraft(Model):
    category: Category
    rationale: str
    verification: str
    evidence_ids: list[str]
    citation_ids: list[str]


class FindingReview(Model):
    decision: Literal["confirm", "reject", "correct"]
    category: Category | None = None
    note: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def correction(self):
        if (self.decision == "correct") != (self.category is not None):
            raise ValueError("Provide a category only when correcting a finding")
        return self


class ReportExportInput(Model):
    format: Literal["html", "pdf"]
