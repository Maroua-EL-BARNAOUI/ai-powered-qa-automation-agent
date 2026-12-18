from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import select

from qa_agent.api.dependencies import IdempotencyKey, IfMatch, Paging, Scope
from qa_agent.api.schemas import Page
from qa_agent.application.common import etag
from qa_agent.application.execution import TERMINAL, Execution
from qa_agent.domain.browser import BindingSpec, EnvironmentCreate, EnvironmentPatch, RunRequest
from qa_agent.domain.catalog import Model
from qa_agent.domain.errors import Problem, missing
from qa_agent.execution.storage import FILES, EvidenceStorage
from qa_agent.persistence.execution_models import (
    Artifact,
    Attempt,
    Binding,
    Environment,
    Run,
    RunItem,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["Browser execution"])


class EnvironmentOut(Model):
    id: UUID
    slug: str
    name: str
    enabled: bool
    revision_id: UUID
    target: str
    browser: str


class BindingOut(BindingSpec):
    id: UUID
    case_revision_id: UUID
    binding_version: int
    review_state: str


class QueuedRun(Model):
    id: UUID
    state: str
    selected_case_count: int
    status_url: str


class ItemOut(Model):
    id: UUID
    case_id: UUID
    case_revision_id: UUID
    binding_id: UUID
    priority: str
    status: str
    reason: str | None
    attempt_id: UUID | None


class SummaryOut(Model):
    run_id: UUID
    state: str
    counts: dict[str, int]
    pass_rate: float | None
    failure_rate: float | None
    required_coverage: float | None
    exercised_coverage: float | None
    coverage_scope_size: int
    design_covered_count: int
    exercised_criteria_count: int
    critical_failures: list[ItemOut]


class RunOut(Model):
    id: UUID
    environment_revision_id: UUID
    requested_by: UUID
    state: str
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    cancellation_requested_at: datetime | None
    counts: dict[str, int]


class ArtifactOut(Model):
    id: UUID
    kind: str
    byte_size: int
    media_type: str
    checksum: str
    content_url: str


class StepOut(Model):
    position: int
    action: str
    status: str
    duration_ms: int
    detail: str | None


class AttemptOut(Model):
    id: UUID
    run_item_id: UUID
    attempt_number: int
    status: str
    started_at: datetime
    finished_at: datetime | None
    duration_ms: int
    error_code: str | None
    detail: str | None
    capture_errors: list[str]
    steps: list[StepOut]
    artifacts: list[ArtifactOut]


def run_out(execution, run):
    return RunOut(
        id=run.id,
        environment_revision_id=run.environment_revision_id,
        requested_by=run.requested_by,
        state=run.state,
        queued_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        cancellation_requested_at=run.cancellation_requested_at,
        counts=execution.summary(run)["counts"],
    )


@router.get("/environments", response_model=Page[EnvironmentOut])
def list_environments(scope: Scope, page: Paging):
    scope.require()
    service = Execution(scope)
    query = select(Environment).where(Environment.project_id == scope.project_id)
    return page.apply(scope.db, query, Environment.id, service.environment_out)


@router.post("/environments", status_code=201, response_model=EnvironmentOut)
def create_environment(data: EnvironmentCreate, scope: Scope, request: Request, response: Response):
    service = Execution(scope)
    env = service.configure_environment(data, request.app.state.settings.demo_origin)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/environments/{env.id}"
    response.headers["ETag"] = etag(env)
    return service.environment_out(env)


@router.get("/environments/{env_id}", response_model=EnvironmentOut)
def read_environment(env_id: UUID, scope: Scope, response: Response):
    scope.require()
    env = scope.get(Environment, env_id)
    response.headers["ETag"] = etag(env)
    return Execution(scope).environment_out(env)


@router.patch("/environments/{env_id}", response_model=EnvironmentOut)
def patch_environment(
    env_id: UUID,
    data: EnvironmentPatch,
    scope: Scope,
    request: Request,
    response: Response,
    if_match: IfMatch = None,
):
    service = Execution(scope)
    env = service.configure_environment(
        data,
        request.app.state.settings.demo_origin,
        env_id=env_id,
        version=if_match,
    )
    response.headers["ETag"] = etag(env)
    return service.environment_out(env)


@router.post(
    "/cases/{case_id}/revisions/{revision_id}/bindings", status_code=201, response_model=BindingOut
)
def create_binding(
    case_id: UUID, revision_id: UUID, data: BindingSpec, scope: Scope, response: Response
):
    service = Execution(scope)
    binding = service.add_binding(case_id, revision_id, data)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/bindings/{binding.id}"
    return service.binding_out(binding)


@router.get("/cases/{case_id}/revisions/{revision_id}/bindings", response_model=Page[BindingOut])
def list_bindings(case_id: UUID, revision_id: UUID, scope: Scope, page: Paging):
    scope.require()
    service = Execution(scope)
    service.case_revision(case_id, revision_id)
    query = select(Binding).where(
        Binding.project_id == scope.project_id,
        Binding.case_revision_id == revision_id,
    )
    return page.apply(scope.db, query, Binding.binding_version, service.binding_out)


@router.get("/bindings/{binding_id}", response_model=BindingOut)
def read_binding(binding_id: UUID, scope: Scope):
    scope.require()
    return Execution(scope).binding_out(scope.get(Binding, binding_id))


@router.post("/runs", status_code=202, response_model=QueuedRun)
def queue_run(data: RunRequest, scope: Scope, response: Response, idempotency_key: IdempotencyKey):
    queued = Execution(scope).queue(data, idempotency_key)
    response.headers["Location"] = queued["status_url"]
    return queued


@router.get("/runs", response_model=Page[RunOut])
def list_runs(scope: Scope, page: Paging):
    scope.require()
    service = Execution(scope)
    return page.apply(
        scope.db,
        select(Run).where(Run.project_id == scope.project_id),
        Run.id,
        lambda run: run_out(service, run),
    )


@router.get("/runs/{run_id}", response_model=RunOut)
def read_run(run_id: UUID, scope: Scope):
    scope.require()
    return run_out(Execution(scope), scope.get(Run, run_id))


@router.post("/runs/{run_id}/cancel", response_model=RunOut, responses={202: {"model": RunOut}})
def cancel_run(run_id: UUID, scope: Scope, response: Response):
    service = Execution(scope)
    run = service.cancel(run_id)
    response.status_code = 200 if run.state in TERMINAL else 202
    return run_out(service, run)


@router.get("/runs/{run_id}/summary", response_model=SummaryOut)
def summary(run_id: UUID, scope: Scope):
    scope.require()
    return Execution(scope).summary(scope.get(Run, run_id))


@router.get("/runs/{run_id}/items", response_model=Page[ItemOut])
def list_items(run_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(Run, run_id)
    service = Execution(scope)
    return page.apply(scope.db, service.items(run_id), RunItem.id, service.item_out)


@router.get("/runs/{run_id}/items/{item_id}/attempts", response_model=Page[AttemptOut])
def list_attempts(run_id: UUID, item_id: UUID, scope: Scope, page: Paging):
    scope.require()
    item = scope.get(RunItem, item_id)
    if item.run_id != run_id:
        raise missing()
    service = Execution(scope)
    return page.apply(
        scope.db, service.item_attempts(item.id), Attempt.attempt_number, service.attempt_out
    )


@router.get("/attempts/{attempt_id}", response_model=AttemptOut)
def read_attempt(attempt_id: UUID, scope: Scope):
    scope.require()
    return Execution(scope).attempt_out(scope.get(Attempt, attempt_id))


@router.get("/artifacts/{artifact_id}", response_model=ArtifactOut)
def read_artifact(artifact_id: UUID, scope: Scope):
    scope.require()
    return Execution(scope).artifact_out(scope.get(Artifact, artifact_id))


@router.get("/artifacts/{artifact_id}/content")
def download_artifact(artifact_id: UUID, scope: Scope, request: Request):
    scope.require()
    artifact = scope.get(Artifact, artifact_id)
    path = EvidenceStorage(request.app.state.settings.artifact_dir).content_path(artifact)
    if not path.is_file() or path.is_symlink():
        raise Problem(410, "artifact_unavailable", "The evidence file is no longer available.")
    scope.audit("artifact.downloaded", artifact.id)
    name, _, _ = FILES[artifact.kind]
    return FileResponse(
        path,
        media_type=artifact.media_type,
        filename=name,
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
