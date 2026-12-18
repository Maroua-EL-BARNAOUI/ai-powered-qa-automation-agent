from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Response, UploadFile

from qa_agent.api.dependencies import IdempotencyKey, Paging, Scope
from qa_agent.api.schemas import ImportCommitOut, ImportOut, ImportRowOut, Page
from qa_agent.application.imports import MAX_BYTES, Imports
from qa_agent.domain.catalog import EDITORS
from qa_agent.persistence.models import ImportRow

router = APIRouter(prefix="/projects/{project_id}/import-batches", tags=["Case imports"])


def batch_out(batch):
    return ImportOut(
        id=batch.id,
        file_name=batch.file_name,
        state=batch.state,
        row_count=batch.row_count,
        error_count=batch.error_count,
        expires_at=batch.expires_at,
        committed_at=batch.committed_at,
    )


@router.post("", response_model=ImportOut, status_code=201)
def create_preview(scope: Scope, response: Response, file: Annotated[UploadFile, File()]):
    scope.require(EDITORS)
    batch = Imports(scope).preview(file.filename or "", file.file.read(MAX_BYTES + 1))
    response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/import-batches/{batch.id}"
    return batch_out(batch)


@router.get("/{batch_id}", response_model=ImportOut)
def read_preview(batch_id: UUID, scope: Scope):
    return batch_out(Imports(scope).get(batch_id))


@router.get("/{batch_id}/rows", response_model=Page[ImportRowOut])
def list_preview_rows(batch_id: UUID, scope: Scope, page: Paging):
    imports = Imports(scope)
    imports.get(batch_id)

    def render(row):
        action = "skip" if row.errors else ("update" if row.observed_revision_id else "create")
        return ImportRowOut(
            row_number=row.row_number, draft=row.draft, errors=row.errors, proposed_action=action
        )

    return page.apply(scope.db, imports.rows(batch_id), ImportRow.row_number, render)


@router.post("/{batch_id}/commit", response_model=ImportCommitOut)
def commit_preview(batch_id: UUID, scope: Scope, idempotency_key: IdempotencyKey):
    return Imports(scope).commit(batch_id, idempotency_key)
