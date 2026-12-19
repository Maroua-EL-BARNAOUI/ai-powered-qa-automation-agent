from uuid import UUID

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy import select

from qa_agent.api.dependencies import IdempotencyKey, IfMatch, Paging, Scope
from qa_agent.api.schemas import Page
from qa_agent.application.common import etag
from qa_agent.application.knowledge import Knowledge
from qa_agent.application.quality import Quality
from qa_agent.domain.catalog import Model
from qa_agent.domain.errors import Problem, missing
from qa_agent.domain.knowledge import (
    ApplicationLogInput,
    FindingReview,
    ReportExportInput,
    SourceContent,
    SourceCreate,
)
from qa_agent.execution.storage import EvidenceStorage
from qa_agent.persistence.execution_models import Attempt, Run
from qa_agent.persistence.knowledge_models import (
    FailureFinding,
    KnowledgeChunk,
    KnowledgeSource,
    ReportExport,
    RunReport,
)
from qa_agent.persistence.models import Revision

router = APIRouter(prefix="/projects/{project_id}", tags=["Knowledge, findings and reports"])


class QueuedResource(Model):
    id: UUID
    state: str
    status_url: str


def locate(response, scope, endpoint, id_):
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/{endpoint}/{id_}"


@router.get("/knowledge-sources", response_model=Page[dict])
def list_sources(scope: Scope, page: Paging):
    scope.require()
    service = Knowledge(scope)
    query = select(KnowledgeSource).where(KnowledgeSource.project_id == scope.project_id)
    return page.apply(scope.db, query, KnowledgeSource.id, service.source_out)


@router.post("/knowledge-sources", status_code=202)
def create_source(data: SourceCreate, response: Response, scope: Scope):
    service = Knowledge(scope)
    source = service.save(data)
    locate(response, scope, "knowledge-sources", source.id)
    return service.source_out(source)


@router.get("/knowledge-sources/{source_id}")
def read_source(source_id: UUID, scope: Scope):
    scope.require()
    return Knowledge(scope).source_out(scope.get(KnowledgeSource, source_id))


@router.post("/knowledge-sources/{source_id}/revisions", status_code=202)
def revise_source(source_id: UUID, data: SourceContent, response: Response, scope: Scope):
    service = Knowledge(scope)
    source = service.save(data, source_id=source_id)
    locate(response, scope, "knowledge-sources", source.id)
    return service.source_out(source)


@router.post("/knowledge-sources/{source_id}/retire")
def retire_source(source_id: UUID, scope: Scope):
    service = Knowledge(scope)
    return service.source_out(service.retire(source_id))


@router.get("/knowledge-chunks/{chunk_id}")
def read_chunk(chunk_id: UUID, scope: Scope):
    scope.require()
    return Knowledge(scope).citation(scope.get(KnowledgeChunk, chunk_id))


@router.get("/cases/{case_id}/revisions/{revision_id}/citations")
def case_citations(case_id: UUID, revision_id: UUID, scope: Scope):
    scope.require()
    if scope.get(Revision, revision_id).case_id != case_id:
        raise missing()
    return {"items": Knowledge(scope).citations(case_revision_id=revision_id)}


@router.get("/attempts/{attempt_id}/logs")
def read_logs(attempt_id: UUID, scope: Scope):
    scope.require()
    attempt = scope.get(Attempt, attempt_id)
    return {
        "items": [
            record
            for record in Quality(scope).evidence(attempt)
            if record["kind"] == "submitted_application_log"
        ]
    }


@router.post("/attempts/{attempt_id}/logs", status_code=201)
def attach_log(attempt_id: UUID, data: ApplicationLogInput, response: Response, scope: Scope):
    entry = Quality(scope).append_log(attempt_id, data)
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/attempts/{attempt_id}/logs"
    return {
        "id": entry.id,
        "attempt_id": entry.attempt_id,
        "source": entry.source,
        "request_ref": entry.request_ref,
        "actor_id": entry.actor_id,
    }


@router.get("/attempts/{attempt_id}/analyses", response_model=Page[dict])
def analyses(attempt_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(Attempt, attempt_id)
    service = Quality(scope)
    query = select(FailureFinding).where(
        FailureFinding.project_id == scope.project_id,
        FailureFinding.attempt_id == attempt_id,
    )
    return page.apply(scope.db, query, FailureFinding.version, service.finding_out)


@router.post("/attempts/{attempt_id}/analyses", status_code=202, response_model=QueuedResource)
def analyze(attempt_id: UUID, scope: Scope, response: Response, idempotency_key: IdempotencyKey):
    queued = Quality(scope).queue_finding(attempt_id, idempotency_key)
    response.headers["Location"] = queued["status_url"]
    return queued


@router.get("/failure-analyses/{finding_id}")
def read_finding(finding_id: UUID, scope: Scope, response: Response):
    scope.require()
    finding = scope.get(FailureFinding, finding_id)
    response.headers["ETag"] = etag(finding)
    return Quality(scope).finding_out(finding)


@router.patch("/failure-analyses/{finding_id}")
def review_finding(
    finding_id: UUID,
    data: FindingReview,
    scope: Scope,
    response: Response,
    if_match: IfMatch = None,
):
    service = Quality(scope)
    finding = service.review_finding(finding_id, data, if_match)
    response.headers["ETag"] = etag(finding)
    return service.finding_out(finding)


def report_out(report):
    return {
        "id": report.id,
        "run_id": report.run_id,
        "version": report.version,
        "state": report.state,
        "error_code": report.error_code,
        "snapshot": report.snapshot,
    }


@router.get("/reports", response_model=Page[dict])
def project_reports(scope: Scope, page: Paging):
    scope.require()
    query = select(RunReport).where(RunReport.project_id == scope.project_id)
    return page.apply(scope.db, query, RunReport.id, report_out)


@router.get("/runs/{run_id}/reports", response_model=Page[dict])
def reports(run_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(Run, run_id)
    query = select(RunReport).where(
        RunReport.project_id == scope.project_id, RunReport.run_id == run_id
    )
    return page.apply(scope.db, query, RunReport.version, report_out)


@router.post("/runs/{run_id}/reports", status_code=202, response_model=QueuedResource)
def queue_report(run_id: UUID, scope: Scope, response: Response, idempotency_key: IdempotencyKey):
    queued = Quality(scope).queue_report(run_id, idempotency_key)
    response.headers["Location"] = queued["status_url"]
    return queued


@router.get("/reports/{report_id}")
def read_report(report_id: UUID, scope: Scope):
    scope.require()
    return report_out(scope.get(RunReport, report_id))


def export_out(export, scope):
    return {
        "id": export.id,
        "report_id": export.report_id,
        "format": export.format,
        "state": export.state,
        "error_code": export.error_code,
        "checksum": export.checksum,
        "byte_size": export.byte_size,
        "content_url": f"/api/v1/projects/{scope.project_id}/report-exports/{export.id}/content",
    }


@router.get("/reports/{report_id}/exports", response_model=Page[dict])
def exports(report_id: UUID, scope: Scope, page: Paging):
    scope.require()
    scope.get(RunReport, report_id)
    query = select(ReportExport).where(
        ReportExport.project_id == scope.project_id,
        ReportExport.report_id == report_id,
    )
    return page.apply(scope.db, query, ReportExport.id, lambda export: export_out(export, scope))


@router.post("/reports/{report_id}/exports", status_code=202, response_model=QueuedResource)
def queue_export(
    report_id: UUID,
    data: ReportExportInput,
    scope: Scope,
    response: Response,
    idempotency_key: IdempotencyKey,
):
    queued = Quality(scope).queue_export(report_id, data.format, idempotency_key)
    response.headers["Location"] = queued["status_url"]
    return queued


@router.get("/report-exports/{export_id}")
def read_export(export_id: UUID, scope: Scope):
    scope.require()
    return export_out(scope.get(ReportExport, export_id), scope)


@router.get("/report-exports/{export_id}/content")
def download_export(export_id: UUID, request: Request, scope: Scope):
    scope.require()
    export = scope.get(ReportExport, export_id)
    if export.state != "ready" or export.storage_key is None:
        raise Problem(409, "export_not_ready", "Wait for a successful export.")
    path = EvidenceStorage(request.app.state.settings.artifact_dir).path(export.storage_key)
    if not path.is_file() or path.is_symlink():
        raise Problem(410, "export_unavailable", "The stored export is no longer available.")
    scope.audit("report.export_downloaded", export.id)
    return FileResponse(
        path,
        filename=f"qa-report-{export.report_id}.{export.format}",
        media_type="application/pdf" if export.format == "pdf" else "text/html",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
