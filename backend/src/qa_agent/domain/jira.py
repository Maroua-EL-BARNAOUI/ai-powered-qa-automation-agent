from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, SecretStr, StringConstraints

from qa_agent.domain.catalog import Detail, Model

JiraSite = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,61}[a-z0-9]$")]
ProjectKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{1,14}$")]
IssueKey = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]{1,14}-[1-9][0-9]{0,11}$")]
IssueType = Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,11}$")]
Summary = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]


class JiraCredential(Model):
    email: str = Field(min_length=3, max_length=254)
    token: SecretStr


class JiraMapping(Model):
    site: JiraSite
    project_key: ProjectKey
    issue_type_id: IssueType


class JiraDraftContent(Model):
    summary: Summary
    expected_result: Detail
    observed_result: Detail
    reproduction_steps: list[Detail] = Field(min_length=1, max_length=20)


class JiraDraftCreate(JiraDraftContent):
    attempt_id: UUID


class IssueSummary(Model):
    key: IssueKey
    summary: str
    status: str | None
    priority: str | None
    issue_type: str | None
    url: str


class JiraResult(Model):
    id: UUID
    draft_revision_id: UUID
    state: Literal["queued", "submitting", "created", "failed", "outcome_unknown"]
    issue_key: IssueKey | None
    issue_url: str | None
    error_code: str | None
