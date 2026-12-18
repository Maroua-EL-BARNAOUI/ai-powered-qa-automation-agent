import hashlib
import json
from datetime import UTC, timedelta
from uuid import UUID

from sqlalchemy import func, select

from qa_agent.application.catalog import Catalog
from qa_agent.application.common import ProjectAccess, require_version
from qa_agent.application.coverage import RunCoverage
from qa_agent.domain.browser import BindingSpec, RunRequest
from qa_agent.domain.catalog import EDITORS, REVIEWERS, ReviewState, Role
from qa_agent.domain.errors import conflict, denied, missing
from qa_agent.persistence.execution_models import (
    Artifact,
    Attempt,
    Binding,
    Environment,
    EnvironmentRevision,
    Run,
    RunItem,
    RunJob,
    StepResult,
)
from qa_agent.persistence.models import (
    Case,
    IdempotencyRecord,
    Review,
    Revision,
    Suite,
    SuiteCase,
    now,
)

ADMIN = frozenset({Role.ADMIN})
TERMINAL = frozenset({"completed", "cancelled", "interrupted"})
OUTCOMES = ("passed", "failed", "errored", "skipped", "cancelled", "incomplete", "pending")


class Execution:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def environment_revision(self, env_id: UUID):
        return self.db.scalar(
            select(EnvironmentRevision)
            .where(
                EnvironmentRevision.project_id == self.pid,
                EnvironmentRevision.environment_id == env_id,
            )
            .order_by(EnvironmentRevision.revision_number.desc())
            .limit(1)
        )

    def configure_environment(self, data, origin, *, env_id=None, version=None):
        self.scope.require(ADMIN, write=True)
        if env_id is None:
            if self.db.scalar(
                select(Environment.id).where(
                    Environment.project_id == self.pid,
                    Environment.slug == data.slug,
                )
            ):
                raise conflict("duplicate_key", "This environment slug already exists.")
            env = Environment(project_id=self.pid, slug=data.slug, name=data.name)
            self.db.add(env)
            self.db.flush()
            number = 1
        else:
            env = self.scope.get(Environment, env_id)
            require_version(env, version)
            current = self.environment_revision(env_id)
            if data.name is not None:
                env.name = data.name
            if data.enabled is not None:
                env.enabled = data.enabled
            env.edit_version += 1
            number = current.revision_number + 1
            if data.target is None:
                self.scope.audit("environment.updated", env.id, enabled=env.enabled)
                return env
        revision = EnvironmentRevision(
            project_id=self.pid,
            environment_id=env.id,
            revision_number=number,
            target=data.target,
            origin=origin,
        )
        self.db.add(revision)
        self.db.flush()
        self.scope.audit("environment.configured", env.id, revision_id=str(revision.id))
        return env

    def environment_out(self, env):
        revision = self.environment_revision(env.id)
        return {
            "id": env.id,
            "slug": env.slug,
            "name": env.name,
            "enabled": env.enabled,
            "revision_id": revision.id,
            "target": revision.target,
            "browser": revision.browser,
        }

    def add_binding(self, case_id, revision_id, spec: BindingSpec):
        self.scope.require(EDITORS, write=True)
        revision = self.case_revision(case_id, revision_id)
        case = self.scope.get(Case, revision.case_id)
        if case.archived_at is not None:
            raise conflict("case_archived", "Restore the case before adding a binding.")
        number = (
            self.db.scalar(
                select(func.max(Binding.binding_version)).where(
                    Binding.project_id == self.pid,
                    Binding.case_revision_id == revision.id,
                )
            )
            or 0
        )
        binding = Binding(
            project_id=self.pid,
            case_revision_id=revision.id,
            binding_version=number + 1,
            creator_id=self.scope.user_id,
            spec=spec.model_dump(mode="json"),
        )
        self.db.add(binding)
        self.db.flush()
        self.scope.audit("binding.created", binding.id, case_revision_id=str(revision.id))
        return binding

    def case_revision(self, case_id, revision_id):
        revision = self.scope.get(Revision, revision_id)
        if revision.case_id != case_id:
            raise missing()
        return revision

    def binding_out(self, binding):
        state = self.db.scalar(
            select(Review.state).where(Review.automation_binding_id == binding.id)
        )
        return {
            "id": binding.id,
            "case_revision_id": binding.case_revision_id,
            "binding_version": binding.binding_version,
            "review_state": state or "draft",
            **binding.spec,
        }

    def binding_review_request(self, binding_id):
        self.scope.require(EDITORS, write=True)
        binding = self.scope.get(Binding, binding_id)
        self._eligible_binding_review(binding)
        if self.db.scalar(select(Review.id).where(Review.automation_binding_id == binding.id)):
            raise conflict("review_exists", "A review already exists for this binding.")
        review = Review(
            project_id=self.pid, automation_binding_id=binding.id, requested_by=self.scope.user_id
        )
        self.db.add(review)
        self.db.flush()
        self.scope.audit("binding.review_requested", review.id, binding_id=str(binding.id))
        return review

    def _eligible_binding_review(self, binding):
        revision = self.scope.get(Revision, binding.case_revision_id)
        case = self.scope.get(Case, revision.case_id)
        latest = self.db.scalar(
            select(func.max(Binding.binding_version)).where(
                Binding.project_id == self.pid,
                Binding.case_revision_id == revision.id,
            )
        )
        if case.archived_at is not None or binding.binding_version != latest:
            raise conflict("revision_ineligible", "Choose the latest binding for an active case.")

    def decide_review(self, review_id, decision, rationale, version):
        self.scope.require(REVIEWERS, write=True)
        review = self.scope.get(Review, review_id)
        if review.automation_binding_id is None:
            return Catalog(self.scope).decide_review(review_id, decision, rationale, version)
        require_version(review, version)
        if review.state != ReviewState.PENDING:
            raise conflict("review_terminal", "This review already has a decision.")
        if decision == "approve":
            self._eligible_binding_review(self.scope.get(Binding, review.automation_binding_id))
        review.state = ReviewState.APPROVED if decision == "approve" else ReviewState.REJECTED
        review.decided_by = self.scope.user_id
        review.decided_at = now()
        review.rationale = rationale
        review.edit_version += 1
        self.scope.audit("binding.review_decided", review.id, decision=decision)
        return review

    def _approved(self, column, resource_id):
        return (
            self.db.scalar(
                select(Review.id).where(
                    Review.project_id == self.pid,
                    column == resource_id,
                    Review.state == ReviewState.APPROVED,
                )
            )
            is not None
        )

    def _choose(self, data):
        if data.suite_id is None:
            selections = []
            for item in data.items:
                revision = self.scope.get(Revision, item.case_revision_id)
                case = self.scope.get(Case, revision.case_id)
                binding = self.scope.get(Binding, item.binding_id)
                if (
                    case.archived_at is not None
                    or binding.case_revision_id != revision.id
                    or not self._approved(Review.case_revision_id, revision.id)
                    or not self._approved(Review.automation_binding_id, binding.id)
                ):
                    raise conflict(
                        "run_selection_ineligible", f"Case {case.key} needs matching approvals."
                    )
                selections.append((revision, binding))
        else:
            suite = self.scope.get(Suite, data.suite_id)
            if suite.archived_at is not None:
                raise conflict("run_selection_ineligible", "Choose an active suite.")
            cases = self.db.scalars(
                select(Case)
                .join(
                    SuiteCase,
                    SuiteCase.case_id == Case.id,
                )
                .where(
                    SuiteCase.project_id == self.pid,
                    SuiteCase.suite_id == suite.id,
                    Case.archived_at.is_(None),
                )
                .order_by(Case.key)
                .limit(26)
            ).all()
            if len(cases) > 25:
                raise conflict("run_selection_ineligible", "Choose at most 25 cases per run.")
            selections = []
            for case in cases:
                revision = self.db.scalar(
                    select(Revision)
                    .join(
                        Review,
                        Review.case_revision_id == Revision.id,
                    )
                    .where(
                        Revision.project_id == self.pid,
                        Revision.case_id == case.id,
                        Review.state == ReviewState.APPROVED,
                    )
                    .order_by(Revision.revision_number.desc())
                    .limit(1)
                )
                binding = (
                    None
                    if revision is None
                    else self.db.scalar(
                        select(Binding)
                        .join(
                            Review,
                            Review.automation_binding_id == Binding.id,
                        )
                        .where(
                            Binding.project_id == self.pid,
                            Binding.case_revision_id == revision.id,
                            Review.state == ReviewState.APPROVED,
                        )
                        .order_by(Binding.binding_version.desc())
                        .limit(1)
                    )
                )
                if binding is None:
                    raise conflict(
                        "run_selection_ineligible", f"Case {case.key} needs matching approvals."
                    )
                selections.append((revision, binding))
        if not selections or len({revision.case_id for revision, _ in selections}) != len(
            selections
        ):
            raise conflict("run_selection_ineligible", "Select one approved revision per case.")
        return selections

    def queue(self, data: RunRequest, key: str):
        self.scope.require(REVIEWERS, write=True)
        digest = hashlib.sha256(
            json.dumps(data.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        timestamp = now()
        stored = self.db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.project_id == self.pid,
                IdempotencyRecord.user_id == self.scope.user_id,
                IdempotencyRecord.operation == "queue_run",
                IdempotencyRecord.key == key,
            )
        )
        if (
            stored is not None
            and (
                stored.expires_at
                if stored.expires_at.tzinfo
                else stored.expires_at.replace(tzinfo=UTC)
            )
            > timestamp
        ):
            if stored.request_hash != digest:
                raise conflict(
                    "idempotency_conflict", "This key identifies a different run request."
                )
            return stored.response
        if stored is not None:
            self.db.delete(stored)
            self.db.flush()
        env = self.scope.get(Environment, data.environment_id)
        if not env.enabled:
            raise conflict("run_selection_ineligible", "Choose an enabled environment.")
        chosen = self._choose(data)
        run = Run(
            project_id=self.pid,
            requested_by=self.scope.user_id,
            environment_revision_id=self.environment_revision(env.id).id,
        )
        self.db.add(run)
        self.db.flush()
        items = [
            RunItem(
                project_id=self.pid,
                run_id=run.id,
                case_id=revision.case_id,
                case_revision_id=revision.id,
                binding_id=binding.id,
                priority=revision.priority,
            )
            for revision, binding in chosen
        ]
        self.db.add_all(items)
        self.db.flush()
        RunCoverage(self.scope).snapshot(run.id, data.requirement_revision_ids, items)
        self.db.add(RunJob(project_id=self.pid, run_id=run.id))
        result = {
            "id": str(run.id),
            "state": run.state,
            "selected_case_count": len(chosen),
            "status_url": f"/api/v1/projects/{self.pid}/runs/{run.id}",
        }
        self.db.add(
            IdempotencyRecord(
                project_id=self.pid,
                user_id=self.scope.user_id,
                operation="queue_run",
                key=key,
                resource_id=run.id,
                request_hash=digest,
                response_status=202,
                response=result,
                expires_at=timestamp + timedelta(hours=24),
            )
        )
        self.scope.audit("run.queued", run.id, selected_cases=len(chosen))
        return result

    def cancel(self, run_id):
        role = self.scope.require(REVIEWERS, write=True)
        # Worker and API always lock the job before changing run state.
        job = self.db.scalar(
            select(RunJob)
            .where(
                RunJob.project_id == self.pid,
                RunJob.run_id == run_id,
            )
            .with_for_update()
        )
        if job is None:
            raise missing()
        run = self.scope.get(Run, run_id)
        if run.requested_by != self.scope.user_id and role != Role.ADMIN:
            raise denied()
        if run.state not in TERMINAL and run.cancellation_requested_at is None:
            run.cancellation_requested_at = now()
            self.scope.audit("run.cancel_requested", run.id)
            if run.state == "queued":
                for item in self.db.scalars(self.items(run.id)):
                    item.disposition, item.reason = "cancelled", "run_cancelled"
                run.state, run.finished_at = "cancelled", now()
                job.state = "finished"
        return run

    def items(self, run_id):
        return select(RunItem).where(RunItem.project_id == self.pid, RunItem.run_id == run_id)

    def item_attempts(self, item_id):
        return select(Attempt).where(
            Attempt.project_id == self.pid,
            Attempt.run_item_id == item_id,
        )

    def item_out(self, item):
        attempt = self.db.scalar(
            self.item_attempts(item.id).order_by(Attempt.attempt_number.desc()).limit(1)
        )
        run = self.scope.get(Run, item.run_id)
        status = item.disposition or (
            ("pending" if attempt.status == "running" else attempt.status)
            if attempt
            else ("incomplete" if run.state == "interrupted" else "pending")
        )
        return {
            "id": item.id,
            "case_id": item.case_id,
            "case_revision_id": item.case_revision_id,
            "binding_id": item.binding_id,
            "priority": item.priority,
            "status": status,
            "reason": item.reason,
            "attempt_id": attempt.id if attempt else None,
        }

    def summary(self, run):
        counts = dict.fromkeys(OUTCOMES, 0)
        critical = []
        items_with_verdict = []
        for item in self.db.scalars(self.items(run.id).order_by(RunItem.id)):
            result = self.item_out(item)
            status = result["status"]
            counts[status] += 1
            if status in {"passed", "failed"}:
                items_with_verdict.append(item.id)
            if item.priority == "critical" and status in {"failed", "errored"}:
                critical.append(result)
        verdicts = counts["passed"] + counts["failed"]
        return {
            "run_id": run.id,
            "state": run.state,
            "counts": counts,
            "pass_rate": counts["passed"] / verdicts if verdicts else None,
            "failure_rate": counts["failed"] / verdicts if verdicts else None,
            **RunCoverage(self.scope).metrics(run.id, items_with_verdict),
            "critical_failures": critical,
        }

    def attempt_out(self, attempt):
        steps = self.db.scalars(
            select(StepResult)
            .where(
                StepResult.project_id == self.pid,
                StepResult.attempt_id == attempt.id,
            )
            .order_by(StepResult.position)
        ).all()
        artifacts = self.db.scalars(
            select(Artifact)
            .where(
                Artifact.project_id == self.pid,
                Artifact.attempt_id == attempt.id,
            )
            .order_by(Artifact.kind)
        ).all()
        return {
            "id": attempt.id,
            "run_item_id": attempt.run_item_id,
            "attempt_number": attempt.attempt_number,
            "status": attempt.status,
            "started_at": attempt.created_at,
            "finished_at": attempt.finished_at,
            "duration_ms": attempt.duration_ms,
            "error_code": attempt.error_code,
            "detail": attempt.detail,
            "capture_errors": attempt.capture_errors,
            "steps": [
                {
                    key: getattr(step, key)
                    for key in (
                        "position",
                        "action",
                        "status",
                        "duration_ms",
                        "detail",
                    )
                }
                for step in steps
            ],
            "artifacts": [self.artifact_out(artifact) for artifact in artifacts],
        }

    def artifact_out(self, artifact):
        return {
            "id": artifact.id,
            "kind": artifact.kind,
            "byte_size": artifact.byte_size,
            "media_type": artifact.media_type,
            "checksum": artifact.checksum,
            "content_url": f"/api/v1/projects/{self.pid}/artifacts/{artifact.id}/content",
        }
