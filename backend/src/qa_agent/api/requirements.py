from datetime import datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select

from qa_agent.api.dependencies import IdempotencyKey, IfMatch, Paging, Scope
from qa_agent.api.schemas import Page
from qa_agent.application.common import etag
from qa_agent.application.requirements import Requirements
from qa_agent.domain.catalog import Model
from qa_agent.domain.errors import missing
from qa_agent.domain.requirements import (
    CriterionInput,
    GenerationRequest,
    RequirementAssessment,
    RequirementContent,
    RequirementCreate,
    WorkflowDecision,
)
from qa_agent.persistence.requirement_models import (
    GenerationWorkflow,
    Requirement,
    RequirementRevision,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["Requirements and generation"])


class RequirementSummary(Model):
    id: UUID
    key: str
    title: str
    latest_revision_id: UUID


class CriterionOut(CriterionInput):
    id: UUID


class RequirementRevisionOut(Model):
    id: UUID
    requirement_id: UUID
    revision_number: int
    title: str
    text: str
    author_id: UUID
    created_at: datetime
    acceptance_criteria: list[CriterionOut]


class QueuedWorkflow(Model):
    id: UUID
    state: Literal["queued"]
    status_url: str


class PublishedAssessment(RequirementAssessment):
    requirement_revision_id: UUID
    citations: list[dict]


class DraftReference(Model):
    case_id: UUID
    case_revision_id: UUID
    review_id: UUID | None
    review_state: str


class WorkflowOut(Model):
    id: UUID
    requirement_id: UUID
    requirement_revision_id: UUID
    state: str
    pause_id: UUID | None
    error_code: str | None
    model_id: str | None
    drafts: list[DraftReference]
    analyses: list[PublishedAssessment]


@router.get("/requirements", response_model=Page[RequirementSummary])
def list_requirements(scope: Scope, page: Paging):
    scope.require()
    query = select(Requirement).where(Requirement.project_id == scope.project_id)
    return page.apply(scope.db, query, Requirement.id, Requirements(scope).summary)


@router.post("/requirements", status_code=201, response_model=RequirementSummary)
def create_requirement(data: RequirementCreate, response: Response, scope: Scope):
    service = Requirements(scope)
    requirement, _ = service.save(data)
    response.headers["Location"] = (
        f"/api/v1/projects/{scope.project_id}/requirements/{requirement.id}"
    )
    response.headers["ETag"] = etag(requirement)
    return service.summary(requirement)


@router.get("/requirements/{requirement_id}", response_model=RequirementSummary)
def read_requirement(requirement_id: UUID, response: Response, scope: Scope):
    scope.require()
    requirement = scope.get(Requirement, requirement_id)
    response.headers["ETag"] = etag(requirement)
    return Requirements(scope).summary(requirement)


@router.get("/requirements/{requirement_id}/revisions", response_model=Page[RequirementRevisionOut])
def list_revisions(requirement_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(Requirement, requirement_id)
    service = Requirements(scope)
    return page.apply(
        scope.db,
        service.revisions(requirement_id),
        RequirementRevision.revision_number,
        service.revision_out,
    )


@router.post(
    "/requirements/{requirement_id}/revisions",
    status_code=201,
    response_model=RequirementRevisionOut,
)
def revise_requirement(
    requirement_id: UUID,
    data: RequirementContent,
    response: Response,
    scope: Scope,
    if_match: IfMatch = None,
):
    service = Requirements(scope)
    requirement, revision = service.save(data, requirement_id, version=if_match)
    response.headers["ETag"] = etag(requirement)
    response.headers["Location"] = (
        f"/api/v1/projects/{scope.project_id}/requirements/{requirement.id}/revisions/{revision.id}"
    )
    return service.revision_out(revision)


@router.get(
    "/requirements/{requirement_id}/revisions/{revision_id}", response_model=RequirementRevisionOut
)
def read_revision(requirement_id: UUID, revision_id: UUID, scope: Scope):
    scope.require()
    revision = scope.get(RequirementRevision, revision_id)
    if revision.requirement_id != requirement_id:
        raise missing()
    return Requirements(scope).revision_out(revision)


@router.post("/generations", status_code=202, response_model=QueuedWorkflow)
def queue_generation(
    data: GenerationRequest, scope: Scope, response: Response, idempotency_key: IdempotencyKey
):
    result = Requirements(scope).generation(data, idempotency_key)
    response.headers["Location"] = result["status_url"]
    return result


@router.get("/workflows", response_model=Page[WorkflowOut])
def list_workflows(scope: Scope, page: Paging):
    scope.require()
    query = select(GenerationWorkflow).where(GenerationWorkflow.project_id == scope.project_id)
    return page.apply(scope.db, query, GenerationWorkflow.id, Requirements(scope).workflow_out)


@router.get("/workflows/{workflow_id}", response_model=WorkflowOut)
def read_workflow(workflow_id: UUID, scope: Scope):
    scope.require()
    return Requirements(scope).workflow_out(scope.get(GenerationWorkflow, workflow_id))


@router.post("/workflows/{workflow_id}/decisions", response_model=WorkflowOut)
def decide_workflow(workflow_id: UUID, data: WorkflowDecision, scope: Scope):
    service = Requirements(scope)
    return service.workflow_out(service.decide(workflow_id, data))
