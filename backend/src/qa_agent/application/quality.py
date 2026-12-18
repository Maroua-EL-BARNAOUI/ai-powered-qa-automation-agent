import hashlib
import json
from datetime import UTC, timedelta

from sqlalchemy import func, select

from qa_agent.application.common import ProjectAccess, require_version
from qa_agent.application.execution import TERMINAL, Execution
from qa_agent.application.knowledge import Knowledge, enqueue, redact
from qa_agent.domain.catalog import EDITORS, REVIEWERS
from qa_agent.domain.errors import conflict
from qa_agent.persistence.execution_models import Attempt, Run, RunItem, StepResult
from qa_agent.persistence.knowledge_models import (
    AnalysisJob,
    AttemptLog,
    FailureFinding,
    ReportExport,
    RunReport,
)
from qa_agent.persistence.models import Case, IdempotencyRecord, Revision, now


class Quality:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def append_log(self, attempt_id, data):
        self.scope.require(EDITORS, write=True)
        attempt = self.scope.get(Attempt, attempt_id)
        if attempt.status not in {"failed", "errored"}:
            raise conflict(
                "attempt_not_failed", "Attach diagnostic logs to a failed or errored attempt."
            )
        existing = self.db.scalar(
            select(func.count(AttemptLog.id)).where(
                AttemptLog.project_id == self.pid,
                AttemptLog.attempt_id == attempt.id,
            )
        )
        if existing >= 10:
            raise conflict(
                "attempt_log_limit", "An attempt can have at most ten application log excerpts."
            )
        entry = AttemptLog(
            project_id=self.pid,
            attempt_id=attempt.id,
            actor_id=self.scope.user_id,
            source=redact(data.source),
            request_ref=redact(data.request_ref) if data.request_ref else None,
            text=redact(data.text.strip()),
        )
        if not entry.text:
            raise conflict("empty_log_excerpt", "Add a nonempty application log excerpt.")
        self.db.add(entry)
        self.db.flush()
        self.scope.audit("analysis.log_attached", entry.id, attempt_id=str(attempt.id))
        return entry

    def _submit(self, operation, key, values, make):
        self.scope.require(REVIEWERS, write=True)
        timestamp = now()
        digest = hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()
        stored = self.db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.project_id == self.pid,
                IdempotencyRecord.user_id == self.scope.user_id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.key == key,
            )
        )
        if (
            stored
            and (
                stored.expires_at
                if stored.expires_at.tzinfo
                else stored.expires_at.replace(tzinfo=UTC)
            )
            > timestamp
        ):
            if stored.request_hash != digest:
                raise conflict("idempotency_conflict", "This key identifies a different request.")
            return stored.response
        if stored:
            self.db.delete(stored)
            self.db.flush()
        resource, endpoint = make()
        self.db.flush()
        response = {
            "id": str(resource.id),
            "state": resource.state,
            "status_url": f"/api/v1/projects/{self.pid}/{endpoint}/{resource.id}",
        }
        self.db.add(
            IdempotencyRecord(
                project_id=self.pid,
                user_id=self.scope.user_id,
                operation=operation,
                key=key,
                request_hash=digest,
                resource_id=resource.id,
                response_status=202,
                response=response,
                expires_at=timestamp + timedelta(hours=24),
            )
        )
        return response

    def _create_finding(self, attempt):
        if attempt.status not in {"failed", "errored"}:
            raise conflict("attempt_not_failed", "Analyze a failed or errored attempt.")
        version = (
            self.db.scalar(
                select(func.max(FailureFinding.version)).where(
                    FailureFinding.project_id == self.pid,
                    FailureFinding.attempt_id == attempt.id,
                )
            )
            or 0
        )
        row = FailureFinding(project_id=self.pid, attempt_id=attempt.id, version=version + 1)
        self.db.add(row)
        self.db.flush()
        return row

    def queue_finding(self, attempt_id, key):
        def make():
            finding = self._create_finding(self.scope.get(Attempt, attempt_id))
            enqueue(self.scope, "finding", finding.id)
            self.scope.audit("analysis.queued", finding.id, attempt_id=str(attempt_id))
            return finding, "failure-analyses"

        return self._submit("failure_analysis", key, {"attempt_id": str(attempt_id)}, make)

    def _create_report(self, run):
        if run.state not in TERMINAL:
            raise conflict(
                "run_not_finished", "Wait for the run to finish before creating a report."
            )
        version = (
            self.db.scalar(
                select(func.max(RunReport.version)).where(
                    RunReport.project_id == self.pid,
                    RunReport.run_id == run.id,
                )
            )
            or 0
        )
        row = RunReport(project_id=self.pid, run_id=run.id, version=version + 1)
        self.db.add(row)
        self.db.flush()
        return row

    def queue_report(self, run_id, key):
        def make():
            report = self._create_report(self.scope.get(Run, run_id))
            enqueue(self.scope, "report", report.id)
            self.scope.audit("report.queued", report.id, run_id=str(run_id))
            return report, "reports"

        return self._submit("run_report", key, {"run_id": str(run_id)}, make)

    def queue_export(self, report_id, fmt, key):
        def make():
            report = self.scope.get(RunReport, report_id)
            if report.state != "ready":
                raise conflict("report_not_ready", "Wait for the report snapshot.")
            export = self.db.scalar(
                select(ReportExport).where(
                    ReportExport.project_id == self.pid,
                    ReportExport.report_id == report.id,
                    ReportExport.format == fmt,
                )
            )
            if export is None:
                export = ReportExport(project_id=self.pid, report_id=report.id, format=fmt)
                self.db.add(export)
                self.db.flush()
            if export.state in {"queued", "failed"}:
                if export.state == "failed":
                    export.state, export.error_code = "queued", None
                live_job = self.db.scalar(
                    select(func.count(AnalysisJob.id)).where(
                        AnalysisJob.project_id == self.pid,
                        AnalysisJob.kind == "export",
                        AnalysisJob.resource_id == export.id,
                        AnalysisJob.state.in_(["queued", "running"]),
                    )
                )
                if not live_job:
                    enqueue(self.scope, "export", export.id)
            return export, "report-exports"

        return self._submit(
            "report_export", key, {"report_id": str(report_id), "format": fmt}, make
        )

    def review_finding(self, finding_id, data, version):
        self.scope.require(REVIEWERS, write=True)
        finding = self.scope.get(FailureFinding, finding_id)
        require_version(finding, version)
        if finding.state != "ready" or finding.review is not None:
            raise conflict(
                "finding_review_unavailable", "Review a ready finding without an existing decision."
            )
        finding.review = {
            **data.model_dump(mode="json"),
            "reviewed_by": str(self.scope.user_id),
            "reviewed_at": now().isoformat(),
        }
        finding.edit_version += 1
        self.scope.audit("analysis.reviewed", finding.id, decision=data.decision)
        return finding

    def evidence(self, attempt):
        evidence = [
            {
                "id": f"attempt:{attempt.id}",
                "kind": "attempt",
                "outcome": attempt.status,
                "code": attempt.error_code,
                "text": redact((attempt.detail or "")[:2000]),
            }
        ]
        steps = self.db.scalars(
            select(StepResult)
            .where(
                StepResult.project_id == self.pid,
                StepResult.attempt_id == attempt.id,
            )
            .order_by(StepResult.position)
        ).all()
        evidence.extend(
            {
                "id": f"step:{step.id}",
                "kind": "step",
                "position": step.position,
                "action": step.action,
                "outcome": step.status,
                "text": redact((step.detail or "")[:1500]),
            }
            for step in steps
        )
        logs = self.db.scalars(
            select(AttemptLog)
            .where(
                AttemptLog.project_id == self.pid,
                AttemptLog.attempt_id == attempt.id,
            )
            .order_by(AttemptLog.created_at)
        ).all()
        evidence.extend(
            {
                "id": f"log:{entry.id}",
                "kind": "submitted_application_log",
                "source": entry.source,
                "request_ref": entry.request_ref,
                "text": entry.text[:2500],
            }
            for entry in logs
        )
        return evidence

    def finding_out(self, finding):
        return {
            "id": finding.id,
            "attempt_id": finding.attempt_id,
            "version": finding.version,
            "state": finding.state,
            "result": finding.result,
            "review": finding.review,
            "citations": Knowledge(self.scope).citations(finding_id=finding.id),
            "error_code": finding.error_code,
        }

    def report_snapshot(self, run):
        execution = Execution(self.scope)
        summary = execution.summary(run)
        cases = []
        recommendations = []
        for item in self.db.scalars(execution.items(run.id).order_by(RunItem.id)):
            status = execution.item_out(item)
            case = self.scope.get(Case, item.case_id)
            revision = self.scope.get(Revision, item.case_revision_id)
            row = {"case_key": case.key, "description": revision.description, **status}
            if status["attempt_id"]:
                finding = self.db.scalar(
                    select(FailureFinding)
                    .where(
                        FailureFinding.project_id == self.pid,
                        FailureFinding.attempt_id == status["attempt_id"],
                        FailureFinding.state == "ready",
                    )
                    .order_by(FailureFinding.version.desc())
                    .limit(1)
                )
                if finding:
                    row["finding"] = self.finding_out(finding)
                    if not finding.review or finding.review["decision"] != "reject":
                        recommendations.append(
                            {"case_key": case.key, "action": finding.result["verification"]}
                        )
            cases.append(row)
        if summary["counts"]["incomplete"]:
            recommendations.append(
                {"case_key": "Run", "action": "Reset the fixtures and schedule a fresh run."}
            )
        return json.loads(
            json.dumps(
                {
                    "generated_at": now().isoformat(),
                    "metrics_version": 1,
                    "summary": summary,
                    "cases": cases,
                    "recommendations": recommendations,
                },
                default=str,
            )
        )
