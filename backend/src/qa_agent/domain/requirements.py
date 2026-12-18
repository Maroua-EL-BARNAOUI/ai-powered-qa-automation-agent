from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from qa_agent.domain.catalog import CaseContent, CatalogKey, Detail, Model, Name


class CriterionInput(Model):
    key: CatalogKey
    description: Detail


class RequirementContent(Model):
    title: Name
    text: str = Field(min_length=1, max_length=12000)
    acceptance_criteria: list[CriterionInput] = Field(default_factory=list, max_length=25)

    @model_validator(mode="after")
    def validate_content(self):
        self.text = self.text.strip()
        if not self.text:
            raise ValueError("Enter requirement text")
        if len({item.key for item in self.acceptance_criteria}) != len(self.acceptance_criteria):
            raise ValueError("Criterion keys must be unique within a requirement revision")
        return self


class RequirementCreate(RequirementContent):
    key: CatalogKey


class GenerationRequest(Model):
    requirement_revision_id: UUID
    feature_id: UUID
    suite_id: UUID | None = None


class WorkflowDecision(Model):
    decision: Literal["continue", "cancel"]
    pause_id: UUID
    clarified_requirement_revision_id: UUID | None = None

    @model_validator(mode="after")
    def validate_decision(self):
        if (self.decision == "continue") != (self.clarified_requirement_revision_id is not None):
            raise ValueError("Continuing requires a clarified requirement revision")
        return self


class ReviewQuestion(Model):
    question: str
    blocking: bool
    source_quote: str


class SuggestedCriterion(Model):
    description: str
    source_quote: str


class RequirementAssessment(Model):
    questions: list[ReviewQuestion]
    criteria: list[SuggestedCriterion]


class ProposedCase(CaseContent):
    source_quote: Detail
    criterion_keys: list[CatalogKey] = Field(max_length=25)


class GeneratedCases(Model):
    cases: list[ProposedCase] = Field(min_length=1, max_length=16)
