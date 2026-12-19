from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from sqlalchemy import select

from qa_agent.api.dependencies import IfMatch, Paging, Scope
from qa_agent.api.schemas import (
    CaseCreate,
    CaseOut,
    CasePatch,
    Page,
    ReviewCreate,
    ReviewDecision,
    ReviewOut,
    RevisionCreate,
    RevisionOut,
)
from qa_agent.application.catalog import Catalog
from qa_agent.application.common import etag, require_version
from qa_agent.application.execution import Execution
from qa_agent.application.jira import Jira
from qa_agent.domain.catalog import EDITORS, REVIEWERS, Priority, ReviewState
from qa_agent.persistence.models import Case, Review, Revision, Suite

router = APIRouter(prefix="/projects/{project_id}", tags=["Test cases and reviews"])


@router.get("/cases", response_model=Page[CaseOut])
def list_cases(
    scope: Scope,
    page: Paging,
    feature_id: UUID | None = None,
    suite_id: UUID | None = None,
    priority: Priority | None = None,
    review_state: Literal["draft", "pending", "approved", "rejected"] | None = None,
    archived: bool = False,
):
    scope.require()
    catalog = Catalog(scope)
    query = catalog.list_cases(
        feature_id=feature_id,
        suite_id=suite_id,
        priority=priority,
        review_state=review_state,
        archived=archived,
    )
    return page.apply(scope.db, query, Case.id, catalog.case_summary)


@router.post("/cases", status_code=201, response_model=CaseOut)
def create_case(data: CaseCreate, scope: Scope, response: Response):
    scope.require(EDITORS, write=True)
    catalog = Catalog(scope)
    case, _ = catalog.save_case(data.key, data.feature_id, data)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/cases/{case.id}"
    response.headers["ETag"] = etag(case)
    return catalog.case_summary(case)


@router.get("/cases/{case_id}", response_model=CaseOut)
def read_case(case_id: UUID, scope: Scope, response: Response):
    scope.require()
    case = scope.get(Case, case_id)
    response.headers["ETag"] = etag(case)
    return Catalog(scope).case_summary(case)


@router.patch("/cases/{case_id}", response_model=CaseOut)
def archive_case(
    case_id: UUID, data: CasePatch, scope: Scope, response: Response, if_match: IfMatch = None
):
    catalog = Catalog(scope)
    case = catalog.archive(case_id, data.archived, if_match)
    response.headers["ETag"] = etag(case)
    return catalog.case_summary(case)


@router.get("/cases/{case_id}/revisions", response_model=Page[RevisionOut])
def list_revisions(case_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(Case, case_id)
    catalog = Catalog(scope)
    query = select(Revision).where(
        Revision.project_id == scope.project_id, Revision.case_id == case_id
    )
    return page.apply(
        scope.db, query, Revision.revision_number, lambda item: catalog.revision(case_id, item.id)
    )


@router.post("/cases/{case_id}/revisions", response_model=RevisionOut, status_code=201)
def create_revision(
    case_id: UUID, data: RevisionCreate, scope: Scope, response: Response, if_match: IfMatch = None
):
    scope.require(EDITORS, write=True)
    case = scope.get(Case, case_id)
    require_version(case, if_match)
    catalog = Catalog(scope)
    case, revision = catalog.save_case(case.key, data.feature_id, data, existing=case)
    response.headers["Location"] = (
        f"/api/v1/projects/{scope.project_id}/cases/{case_id}/revisions/{revision.id}"
    )
    response.headers["ETag"] = etag(case)
    return catalog.revision(case_id, revision.id)


@router.get("/cases/{case_id}/revisions/{revision_id}", response_model=RevisionOut)
def read_revision(case_id: UUID, revision_id: UUID, scope: Scope):
    scope.require()
    return Catalog(scope).revision(case_id, revision_id)


@router.get("/suites/{suite_id}/cases", response_model=Page[CaseOut])
def list_suite_cases(suite_id: UUID, scope: Scope, page: Paging, archived: bool = False):
    scope.require()
    scope.get(Suite, suite_id)
    catalog = Catalog(scope)
    return page.apply(
        scope.db,
        catalog.list_cases(suite_id=suite_id, archived=archived),
        Case.id,
        catalog.case_summary,
    )


@router.put("/suites/{suite_id}/cases/{case_id}", status_code=204)
def add_suite_case(suite_id: UUID, case_id: UUID, scope: Scope):
    Catalog(scope).membership(suite_id, case_id, True)


@router.delete("/suites/{suite_id}/cases/{case_id}", status_code=204)
def remove_suite_case(suite_id: UUID, case_id: UUID, scope: Scope):
    Catalog(scope).membership(suite_id, case_id, False)


def review_out(item):
    if item.jira_draft_revision_id is not None:
        target_type, target_id = "jira_draft_revision", item.jira_draft_revision_id
    elif item.automation_binding_id is not None:
        target_type, target_id = "automation_binding", item.automation_binding_id
    else:
        target_type, target_id = "case_revision", item.case_revision_id
    return ReviewOut(
        id=item.id,
        target_type=target_type,
        target_id=target_id,
        state=item.state,
        requested_by=item.requested_by,
        decided_by=item.decided_by,
        decided_at=item.decided_at,
        expires_at=item.expires_at,
        rationale=item.rationale,
    )


@router.get("/reviews", response_model=Page[ReviewOut])
def list_reviews(scope: Scope, page: Paging, state: ReviewState | None = None):
    scope.require()
    query = select(Review).where(Review.project_id == scope.project_id)
    if state is not None:
        query = query.where(Review.state == state)
    return page.apply(scope.db, query, Review.id, review_out)


@router.post("/reviews", response_model=ReviewOut, status_code=201)
def request_review(data: ReviewCreate, scope: Scope, response: Response):
    if data.target_type == "jira_draft_revision":
        review = Jira(scope).request_review(data.target_id)
    elif data.target_type == "automation_binding":
        review = Execution(scope).binding_review_request(data.target_id)
    else:
        review = Catalog(scope).request_review(data.target_id)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/reviews/{review.id}"
    response.headers["ETag"] = etag(review)
    return review_out(review)


@router.get("/reviews/{review_id}", response_model=ReviewOut)
def read_review(review_id: UUID, scope: Scope, response: Response):
    scope.require()
    review = scope.get(Review, review_id)
    response.headers["ETag"] = etag(review)
    return review_out(review)


@router.get("/reviews/{review_id}/target")
def review_target(review_id: UUID, scope: Scope):
    from qa_agent.persistence.execution_models import Binding
    from qa_agent.persistence.jira_models import JiraDraftRevision

    scope.require()
    entry = scope.get(Review, review_id)
    if entry.jira_draft_revision_id:
        revision = scope.get(JiraDraftRevision, entry.jira_draft_revision_id)
        return {"id": revision.id, "destination": revision.destination,
                "fields": revision.fields, "payload_sha256": revision.payload_sha256}
    if entry.automation_binding_id:
        return Execution(scope).binding_out(scope.get(Binding, entry.automation_binding_id))
    revision = scope.get(Revision, entry.case_revision_id)
    return Catalog(scope).revision(revision.case_id, revision.id)


@router.patch("/reviews/{review_id}", response_model=ReviewOut)
def decide_review(
    review_id: UUID,
    data: ReviewDecision,
    scope: Scope,
    response: Response,
    if_match: IfMatch = None,
):
    scope.require(REVIEWERS, write=True)
    current = scope.get(Review, review_id)
    if current.jira_draft_revision_id is not None:
        review = Jira(scope).decide(review_id, data, if_match)
    else:
        review = Execution(scope).decide_review(review_id, data.decision, data.rationale, if_match)
    response.headers["ETag"] = etag(review)
    return review_out(review)
