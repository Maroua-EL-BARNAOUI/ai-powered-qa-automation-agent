import csv
import hashlib
import io
from datetime import UTC, timedelta
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from defusedxml.common import DefusedXmlException
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import ValidationError
from sqlalchemy import select

from qa_agent.application.catalog import Catalog
from qa_agent.application.common import ProjectAccess
from qa_agent.domain.catalog import EDITORS, CaseContent, CatalogKey
from qa_agent.domain.errors import Problem, conflict, missing
from qa_agent.persistence.models import (
    Feature,
    IdempotencyRecord,
    ImportBatch,
    ImportRow,
    Suite,
    now,
)

MAX_BYTES = 5 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_ROWS = 1000
HEADERS = (
    "key",
    "feature_key",
    "suite_key",
    "description",
    "preconditions",
    "steps",
    "expected_result",
    "priority",
    "category",
)


class ImportContent(CaseContent):
    key: CatalogKey
    feature_key: CatalogKey
    suite_key: CatalogKey | None = None


def _excel_rows(data: bytes):
    with ZipFile(io.BytesIO(data)) as archive:
        files = archive.infolist()
        if len(files) > 128 or sum(item.file_size for item in files) > MAX_EXPANDED_BYTES:
            raise Problem(413, "upload_too_large", "The expanded XLSX exceeds the workbook limits.")
    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        if not workbook.worksheets:
            raise Problem(422, "invalid_sheet", "The workbook must contain a worksheet.")
        sheet = workbook.worksheets[0]
        sheet.reset_dimensions()
        for cells in sheet.iter_rows():
            yield [cell.value for cell in cells], any(cell.data_type == "f" for cell in cells)
    finally:
        workbook.close()


def _csv_rows(data: bytes):
    for row in csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True):
        yield row, False


def parse_rows(name: str, data: bytes):
    if len(data) > MAX_BYTES:
        raise Problem(413, "upload_too_large", "The file exceeds 5 MiB.")
    extension = PurePosixPath(name).suffix.lower()
    if extension not in {".csv", ".xlsx"}:
        raise Problem(415, "unsupported_media_type", "Upload a UTF-8 CSV or an XLSX workbook.")
    rows = _csv_rows(data) if extension == ".csv" else _excel_rows(data)
    seen = set()
    parsed = []
    try:
        header, formula = next(rows, ([], False))
        if formula or tuple(header) != HEADERS:
            raise Problem(
                422, "invalid_import_header", "Use the documented import column names and order."
            )
        for position, (cells, formula) in enumerate(rows, 2):
            if position > MAX_ROWS + 1:
                raise Problem(413, "upload_too_large", "The file exceeds 1,000 data rows.")
            if not formula and all(value in (None, "") for value in cells):
                continue
            errors = []
            draft = None
            if formula:
                errors.append({"field": "row", "code": "formula_cell"})
            elif len(cells) != len(HEADERS) or any(
                value is not None and not isinstance(value, str) for value in cells
            ):
                errors.append({"field": "row", "code": "invalid_row_shape"})
            else:
                values = {field: (value or "").strip() for field, value in zip(HEADERS, cells)}
                key = values["key"]
                if key in seen:
                    errors.append({"field": "key", "code": "duplicate_import_key"})
                seen.add(key)
                values["suite_key"] = values["suite_key"] or None
                values["steps"] = [
                    {"instruction": line.strip()}
                    for line in values["steps"].splitlines()
                    if line.strip()
                ]
                try:
                    draft = ImportContent.model_validate(values)
                except ValidationError as exc:
                    errors.extend(
                        {"field": ".".join(map(str, item["loc"])), "code": item["type"]}
                        for item in exc.errors()
                    )
            parsed.append((position, draft, errors))
    except (
        UnicodeError,
        csv.Error,
        BadZipFile,
        InvalidFileException,
        DefusedXmlException,
        KeyError,
        OSError,
        ValueError,
        SyntaxError,
    ) as exc:
        raise Problem(
            422, "invalid_import_file", "The file could not be read in its stated format."
        ) from exc
    finally:
        rows.close()
    if not parsed:
        raise Problem(422, "empty_import", "Include at least one data row.")
    return parsed


def _aware(timestamp):
    return timestamp.replace(tzinfo=UTC) if timestamp.tzinfo is None else timestamp


class Imports:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id
        self.catalog = Catalog(scope)

    def _active_group(self, model, key):
        return self.db.scalar(
            select(model).where(
                model.project_id == self.pid,
                model.key == key,
                model.archived_at.is_(None),
            )
        )

    def preview(self, name: str, content: bytes):
        self.scope.require(EDITORS)
        name = PurePosixPath(name.replace("\\", "/")).name[:255]
        parsed = parse_rows(name, content)
        self.scope.require(EDITORS, write=True)
        batch = ImportBatch(
            project_id=self.pid,
            owner_id=self.scope.user_id,
            file_name=name,
            checksum=hashlib.sha256(content).hexdigest(),
            state="valid",
            row_count=len(parsed),
            error_count=0,
            expires_at=now() + timedelta(hours=24),
        )
        self.db.add(batch)
        self.db.flush()
        for position, draft, errors in parsed:
            revision = feature = suite = None
            if draft is not None and not errors:
                case = self.catalog.case_by_key(draft.key)
                feature = self._active_group(Feature, draft.feature_key)
                suite = self._active_group(Suite, draft.suite_key) if draft.suite_key else None
                if feature is None:
                    errors.append({"field": "feature_key", "code": "unknown_feature"})
                if draft.suite_key and suite is None:
                    errors.append({"field": "suite_key", "code": "unknown_suite"})
                if case is not None:
                    revision = self.catalog.latest(case.id)
                    if case.archived_at is not None:
                        errors.append({"field": "key", "code": "archived_case"})
            if errors:
                batch.error_count += 1
            self.db.add(
                ImportRow(
                    project_id=self.pid,
                    import_batch_id=batch.id,
                    row_number=position,
                    draft=draft.model_dump(mode="json") if draft else None,
                    errors=errors,
                    observed_revision_id=revision.id if revision else None,
                    observed_feature_id=feature.id if feature else None,
                    observed_suite_id=suite.id if suite else None,
                )
            )
        batch.state = "invalid" if batch.error_count else "valid"
        self.scope.audit("import.previewed", batch.id, row_count=batch.row_count, state=batch.state)
        return batch

    def get(self, batch_id, *, write=False):
        self.scope.require(EDITORS, write=write)
        batch = self.scope.get(ImportBatch, batch_id)
        if batch.owner_id != self.scope.user_id:
            raise missing()
        return batch

    def rows(self, batch_id):
        return select(ImportRow).where(
            ImportRow.project_id == self.pid,
            ImportRow.import_batch_id == batch_id,
        )

    def commit(self, batch_id, key):
        batch = self.get(batch_id, write=True)
        request_hash = hashlib.sha256(str(batch.id).encode()).hexdigest()
        stored = self.db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.project_id == self.pid,
                IdempotencyRecord.user_id == self.scope.user_id,
                IdempotencyRecord.operation == "commit_import",
                IdempotencyRecord.key == key,
            )
        )
        timestamp = now()
        if stored is not None and _aware(stored.expires_at) > timestamp:
            if stored.request_hash != request_hash:
                raise conflict("idempotency_conflict", "This key identifies a different import.")
            return stored.response
        if stored is not None:
            self.db.delete(stored)
            self.db.flush()
        if batch.state == "committed":
            result = batch.result
        else:
            if batch.state != "valid":
                raise conflict(
                    "invalid_import_preview", "Correct the file and create a new preview."
                )
            if _aware(batch.expires_at) <= timestamp:
                raise conflict("expired_import_preview", "Create a new preview before committing.")
            result = self._apply(batch)
            batch.state = "committed"
            batch.committed_at = timestamp
            batch.result = result
            self.scope.audit("import.committed", batch.id, **result)
        self.db.add(
            IdempotencyRecord(
                project_id=self.pid,
                user_id=self.scope.user_id,
                operation="commit_import",
                key=key,
                resource_id=batch.id,
                request_hash=request_hash,
                response_status=200,
                response=result,
                expires_at=timestamp + timedelta(hours=24),
            )
        )
        return result

    def _apply(self, batch):
        created = updated = 0
        for row in self.db.scalars(self.rows(batch.id).order_by(ImportRow.row_number)):
            draft = ImportContent.model_validate(row.draft)
            case = self.catalog.case_by_key(draft.key)
            latest_id = self.catalog.latest(case.id).id if case else None
            feature = self._active_group(Feature, draft.feature_key)
            suite = self._active_group(Suite, draft.suite_key) if draft.suite_key else None
            if (
                (case and case.archived_at is not None)
                or latest_id != row.observed_revision_id
                or feature is None
                or feature.id != row.observed_feature_id
                or (draft.suite_key and (suite is None or suite.id != row.observed_suite_id))
            ):
                raise conflict(
                    "stale_import_preview",
                    f"Data changed for row {row.row_number}. Preview the file again.",
                )
            content = CaseContent.model_validate(
                draft.model_dump(exclude={"key", "feature_key", "suite_key"})
            )
            created += case is None
            updated += case is not None
            case, _ = self.catalog.save_case(
                draft.key, feature.id, content, origin="import", existing=case
            )
            if suite is not None:
                self.catalog.membership(suite.id, case.id, True)
        return {"created_count": created, "updated_count": updated}
