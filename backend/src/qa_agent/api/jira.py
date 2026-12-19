from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import select

from qa_agent.api.dependencies import IdempotencyKey, IfMatch, Paging, Scope
from qa_agent.api.schemas import Page
from qa_agent.application.common import etag
from qa_agent.application.jira import Jira
from qa_agent.domain.catalog import Role
from qa_agent.domain.errors import missing
from qa_agent.domain.jira import (
    IssueKey,
    IssueSummary,
    JiraDraftContent,
    JiraDraftCreate,
    JiraMapping,
    JiraResult,
)
from qa_agent.persistence.jira_models import JiraDraft, JiraDraftRevision, JiraSubmission
from qa_agent.persistence.models import AuditEvent

router = APIRouter(prefix="/projects/{project_id}", tags=["Jira"])


def service(scope, request):
    return Jira(scope, request.app.state.jira_cloud)


@router.get("/audit-events", response_model=Page[dict])
def audit_events(
    scope: Scope, page: Paging, action: str | None = None, resource_id: UUID | None = None
):
    scope.require(frozenset({Role.ADMIN}))
    query = select(AuditEvent).where(AuditEvent.project_id == scope.project_id)
    if action is not None:
        query = query.where(AuditEvent.action == action)
    if resource_id is not None:
        query = query.where(AuditEvent.resource_id == resource_id)
    return page.apply(
        scope.db,
        query,
        AuditEvent.id,
        lambda row: {
            "id": row.id,
            "action": row.action,
            "resource_id": row.resource_id,
            "actor_id": row.actor_id,
            "request_id": row.request_id,
            "occurred_at": row.created_at,
            "details": row.details,
        },
    )


def draft_out(jira, draft):
    revision = jira.latest(draft.id)
    return {
        "id": draft.id,
        "attempt_id": draft.attempt_id,
        "latest_revision_id": revision.id,
        "summary": revision.fields["summary"],
    }


def revision_out(revision):
    return {
        "id": revision.id,
        "draft_id": revision.draft_id,
        "version": revision.version,
        "destination": revision.destination,
        "fields": revision.fields,
        "payload_sha256": revision.payload_sha256,
    }


@router.put("/jira-connection", response_model=JiraMapping)
def configure(
    data: JiraMapping, scope: Scope, request: Request, response: Response, if_match: IfMatch = None
):
    jira = service(scope, request)
    connection = jira.configure(data, if_match)
    response.headers["ETag"] = etag(connection)
    return jira.mapping(connection)


@router.get("/jira-connection", response_model=JiraMapping)
def connection(scope: Scope, response: Response):
    scope.require(frozenset({Role.ADMIN}))
    jira = Jira(scope)
    row = jira.current()
    response.headers["ETag"] = etag(row)
    return jira.mapping(row)


@router.get("/jira/issues/{issue_key}", response_model=IssueSummary)
def get_issue(issue_key: IssueKey, scope: Scope, request: Request):
    return service(scope, request).issue(issue_key)


@router.get("/jira-drafts", response_model=Page[dict])
def list_drafts(scope: Scope, page: Paging):
    scope.require()
    jira = Jira(scope)
    query = select(JiraDraft).where(JiraDraft.project_id == scope.project_id)
    return page.apply(scope.db, query, JiraDraft.id, lambda row: draft_out(jira, row))


@router.post("/jira-drafts", status_code=201)
def create_draft(data: JiraDraftCreate, scope: Scope, response: Response):
    jira = Jira(scope)
    draft, _ = jira.save(data)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/jira-drafts/{draft.id}"
    response.headers["ETag"] = etag(draft)
    return draft_out(jira, draft)


@router.get("/jira-drafts/{draft_id}")
def read_draft(draft_id: UUID, scope: Scope, response: Response):
    scope.require()
    draft = scope.get(JiraDraft, draft_id)
    response.headers["ETag"] = etag(draft)
    return draft_out(Jira(scope), draft)


@router.get("/jira-drafts/{draft_id}/revisions", response_model=Page[dict])
def list_revisions(draft_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(JiraDraft, draft_id)
    return page.apply(
        scope.db, Jira(scope).versions(draft_id), JiraDraftRevision.version, revision_out
    )


@router.get("/jira-drafts/{draft_id}/revisions/{revision_id}")
def read_revision(draft_id: UUID, revision_id: UUID, scope: Scope):
    scope.require()
    revision = scope.get(JiraDraftRevision, revision_id)
    if revision.draft_id != draft_id:
        raise missing()
    return revision_out(revision)


@router.post("/jira-drafts/{draft_id}/revisions", status_code=201)
def new_revision(
    draft_id: UUID,
    data: JiraDraftContent,
    scope: Scope,
    response: Response,
    if_match: IfMatch = None,
):
    draft, revision = Jira(scope).save(data, draft_id, version=if_match)
    response.headers["Location"] = (
        f"/api/v1/projects/{scope.project_id}/jira-drafts/{draft.id}/revisions/{revision.id}"
    )
    response.headers["ETag"] = etag(draft)
    return revision_out(revision)


@router.get(
    "/jira-drafts/{draft_id}/revisions/{revision_id}/submission", response_model=JiraResult | None
)
def read_draft_submission(draft_id: UUID, revision_id: UUID, scope: Scope):
    scope.require()
    revision = scope.get(JiraDraftRevision, revision_id)
    if revision.draft_id != draft_id:
        raise missing()
    row = scope.db.scalar(
        select(JiraSubmission).where(
            JiraSubmission.project_id == scope.project_id,
            JiraSubmission.draft_revision_id == revision.id,
        )
    )
    return Jira(scope).result(row) if row is not None else None


@router.post(
    "/jira-drafts/{draft_id}/revisions/{revision_id}/submission",
    status_code=202,
    response_model=JiraResult,
)
def submit_draft(
    draft_id: UUID,
    revision_id: UUID,
    scope: Scope,
    response: Response,
    idempotency_key: IdempotencyKey,
):
    jira = Jira(scope)
    row = jira.submit(revision_id, draft_id=draft_id, key=idempotency_key)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/jira-submissions/{row.id}"
    return jira.result(row)


@router.get("/jira-submissions/{submission_id}", response_model=JiraResult)
def read_submission(submission_id: UUID, scope: Scope):
    scope.require()
    jira = Jira(scope)
    return jira.result(scope.get(JiraSubmission, submission_id))


@router.post("/jira-submissions/{submission_id}/reconcile", response_model=JiraResult)
def reconcile(submission_id: UUID, scope: Scope, request: Request):
    jira = service(scope, request)
    return jira.result(jira.reconcile(submission_id))
