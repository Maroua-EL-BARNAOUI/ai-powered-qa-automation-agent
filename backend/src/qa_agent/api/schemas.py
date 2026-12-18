from datetime import datetime
from typing import Annotated, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from qa_agent.domain.catalog import CaseContent, CatalogKey, Category, Model, Name, Priority, Role

T = TypeVar("T")


class ProblemOut(Model):
    type: str
    title: str
    status: int
    detail: str
    instance: str
    code: str
    request_id: UUID
    errors: list[dict] | None = None


class Page(Model, Generic[T]):
    items: list[T]
    next_cursor: str | None


class ProjectCreate(Model):
    slug: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{1,63}$")]
    name: Name
    initial_admin_user_id: UUID | None = None


class ProjectOut(Model):
    id: UUID
    slug: str
    name: str
    role: Role | None = None


class MemberIn(Model):
    role: Role


class MemberOut(Model):
    user_id: UUID
    display_name: str
    role: Role


class IdentityOut(Model):
    id: UUID
    display_name: str
    is_instance_operator: bool


class GroupCreate(Model):
    key: CatalogKey
    name: Name


class GroupPatch(Model):
    name: Name | None = None
    archived: bool | None = None

    @model_validator(mode="after")
    def some_change(self):
        if self.name is None and self.archived is None:
            raise ValueError("Specify a name or archived state")
        return self


class GroupOut(Model):
    id: UUID
    key: str
    name: str
    archived: bool


class RevisionCreate(CaseContent):
    feature_id: UUID
    criterion_ids: list[UUID] | None = Field(default=None, max_length=25)


class CaseCreate(RevisionCreate):
    key: CatalogKey


class CasePatch(Model):
    archived: bool


class CaseOut(Model):
    id: UUID
    project_id: UUID
    key: str
    latest_revision_id: UUID
    approved_revision_id: UUID | None
    archived: bool
    description: str
    priority: Priority
    category: Category
    feature_id: UUID
    review_state: Literal["draft", "pending", "approved", "rejected"]


class StepOut(Model):
    position: int
    instruction: str
    expected_result: str | None


class RevisionOut(Model):
    id: UUID
    case_id: UUID
    feature_id: UUID
    revision_number: int
    description: str
    preconditions: str
    expected_result: str
    priority: Priority
    category: Category
    origin: Literal["manual", "import", "generated"]
    criterion_ids: list[UUID]
    generation_workflow_id: UUID | None
    source_requirement_revision_id: UUID | None
    source_quote: str | None
    author_id: UUID
    created_at: datetime
    steps: list[StepOut]


class ReviewCreate(Model):
    target_type: Literal["case_revision", "automation_binding", "jira_draft_revision"]
    target_id: UUID


class ReviewDecision(Model):
    decision: Literal["approve", "reject"]
    rationale: str | None = Field(default=None, max_length=2000)


class ReviewOut(Model):
    id: UUID
    target_type: Literal["case_revision", "automation_binding", "jira_draft_revision"]
    target_id: UUID
    state: Literal["pending", "approved", "rejected"]
    requested_by: UUID
    decided_by: UUID | None
    decided_at: datetime | None
    expires_at: datetime | None
    rationale: str | None


class ImportOut(Model):
    id: UUID
    file_name: str
    state: Literal["valid", "invalid", "committed"]
    row_count: int
    error_count: int
    expires_at: datetime
    committed_at: datetime | None


class ImportRowOut(Model):
    row_number: int
    draft: dict | None
    errors: list[dict[str, str]]
    proposed_action: Literal["create", "update", "skip"]


class ImportCommitOut(Model):
    created_count: int
    updated_count: int
