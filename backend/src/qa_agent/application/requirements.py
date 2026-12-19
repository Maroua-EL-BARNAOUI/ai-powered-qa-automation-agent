import hashlib
import json
from datetime import UTC, timedelta
from uuid import uuid4

from sqlalchemy import select

from qa_agent.application.common import ProjectAccess, require_version
from qa_agent.application.knowledge import Knowledge
from qa_agent.domain.catalog import EDITORS, Role
from qa_agent.domain.errors import conflict, denied, missing
from qa_agent.persistence.models import Feature, IdempotencyRecord, Review, Revision, Suite, now
from qa_agent.persistence.requirement_models import (
    Criterion,
    GenerationJob,
    GenerationWorkflow,
    Requirement,
    RequirementAnalysis,
    RequirementRevision,
)


def aware(timestamp):
    return timestamp if timestamp.tzinfo is not None else timestamp.replace(tzinfo=UTC)


class Requirements:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def latest(self, requirement_id):
        return self.db.scalar(
            self.revisions(requirement_id)
            .order_by(
                RequirementRevision.revision_number.desc(),
            )
            .limit(1)
        )

    def revisions(self, requirement_id):
        return select(RequirementRevision).where(
            RequirementRevision.project_id == self.pid,
            RequirementRevision.requirement_id == requirement_id,
        )

    def save(self, content, requirement_id=None, *, version=None):
        self.scope.require(EDITORS, write=True)
        if requirement_id is None:
            if self.db.scalar(
                select(Requirement.id).where(
                    Requirement.project_id == self.pid,
                    Requirement.key == content.key,
                )
            ):
                raise conflict("duplicate_key", "This requirement key is already in use.")
            requirement = Requirement(project_id=self.pid, key=content.key)
            self.db.add(requirement)
            self.db.flush()
            number = 1
        else:
            requirement = self.scope.get(Requirement, requirement_id)
            require_version(requirement, version)
            requirement.edit_version += 1
            number = self.latest(requirement.id).revision_number + 1
        revision = RequirementRevision(
            project_id=self.pid,
            requirement_id=requirement.id,
            revision_number=number,
            title=content.title,
            text=content.text,
            author_id=self.scope.user_id,
        )
        self.db.add(revision)
        self.db.flush()
        for item in content.acceptance_criteria:
            self.db.add(
                Criterion(
                    project_id=self.pid,
                    requirement_revision_id=revision.id,
                    key=item.key,
                    description=item.description,
                )
            )
        self.scope.audit(
            "requirement.revision_created", requirement.id, revision_id=str(revision.id)
        )
        return requirement, revision

    def summary(self, requirement):
        revision = self.latest(requirement.id)
        return {
            "id": requirement.id,
            "key": requirement.key,
            "title": revision.title,
            "latest_revision_id": revision.id,
        }

    def criteria(self, revision_id):
        return self.db.scalars(
            select(Criterion)
            .where(
                Criterion.project_id == self.pid,
                Criterion.requirement_revision_id == revision_id,
            )
            .order_by(Criterion.key)
        ).all()

    def revision_out(self, revision):
        criteria = self.criteria(revision.id)
        return {
            "id": revision.id,
            "requirement_id": revision.requirement_id,
            "revision_number": revision.revision_number,
            "title": revision.title,
            "text": revision.text,
            "author_id": revision.author_id,
            "created_at": revision.created_at,
            "acceptance_criteria": [
                {"id": item.id, "key": item.key, "description": item.description}
                for item in criteria
            ],
        }

    def generation(self, data, key):
        self.scope.require(EDITORS, write=True)
        timestamp = now()
        digest = hashlib.sha256(
            json.dumps(data.model_dump(mode="json"), sort_keys=True).encode()
        ).hexdigest()
        stored = self.db.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.project_id == self.pid,
                IdempotencyRecord.user_id == self.scope.user_id,
                IdempotencyRecord.operation == "queue_generation",
                IdempotencyRecord.key == key,
            )
        )
        if stored and aware(stored.expires_at) > timestamp:
            if digest != stored.request_hash:
                raise conflict(
                    "idempotency_conflict", "This key identifies another generation request."
                )
            return stored.response
        if stored:
            self.db.delete(stored)
            self.db.flush()
        revision = self.scope.get(RequirementRevision, data.requirement_revision_id)
        feature = self.scope.get(Feature, data.feature_id)
        suite = self.scope.get(Suite, data.suite_id) if data.suite_id else None
        if feature.archived_at is not None or (suite and suite.archived_at is not None):
            raise conflict("archived_resource", "Select an active feature and suite.")
        workflow = GenerationWorkflow(
            project_id=self.pid,
            requirement_revision_id=revision.id,
            initiated_by=self.scope.user_id,
            feature_id=feature.id,
            suite_id=suite.id if suite else None,
        )
        self.db.add(workflow)
        self.db.flush()
        self.enqueue(workflow)
        result = {
            "id": str(workflow.id),
            "state": workflow.state,
            "status_url": f"/api/v1/projects/{self.pid}/workflows/{workflow.id}",
        }
        self.db.add(
            IdempotencyRecord(
                project_id=self.pid,
                user_id=self.scope.user_id,
                operation="queue_generation",
                key=key,
                resource_id=workflow.id,
                request_hash=digest,
                response_status=202,
                response=result,
                expires_at=timestamp + timedelta(hours=24),
            )
        )
        self.scope.audit("generation.queued", workflow.id, revision_id=str(revision.id))
        return result

    def enqueue(self, workflow):
        self.db.add(
            GenerationJob(
                project_id=self.pid,
                workflow_id=workflow.id,
                requirement_revision_id=workflow.requirement_revision_id,
            )
        )

    def workflow_out(self, workflow):
        analyses = self.db.scalars(
            select(RequirementAnalysis)
            .where(
                RequirementAnalysis.project_id == self.pid,
                RequirementAnalysis.workflow_id == workflow.id,
            )
            .order_by(RequirementAnalysis.created_at)
        ).all()
        revisions = self.db.scalars(
            select(Revision)
            .where(
                Revision.project_id == self.pid,
                Revision.generation_workflow_id == workflow.id,
            )
            .order_by(Revision.case_id, Revision.revision_number.desc())
        ).all()
        drafts = {}
        for revision in revisions:
            if revision.case_id not in drafts:
                review = self.db.scalar(
                    select(Review).where(Review.case_revision_id == revision.id)
                )
                drafts[revision.case_id] = {
                    "case_id": revision.case_id,
                    "case_revision_id": revision.id,
                    "review_id": review.id if review else None,
                    "review_state": review.state if review else "draft",
                }
        return {
            "id": workflow.id,
            "requirement_id": self.scope.get(RequirementRevision, workflow.requirement_revision_id).requirement_id,
            "requirement_revision_id": workflow.requirement_revision_id,
            "state": workflow.state,
            "pause_id": workflow.pause_id,
            "error_code": workflow.error_code,
            "model_id": workflow.model_id,
            "drafts": list(drafts.values()),
            "analyses": [
                {
                    "requirement_revision_id": item.requirement_revision_id,
                    **item.assessment,
                    "citations": Knowledge(self.scope).citations(requirement_analysis_id=item.id),
                }
                for item in analyses
            ],
        }

    def decide(self, workflow_id, decision):
        role = self.scope.require(EDITORS, write=True)
        workflow = self.scope.get(GenerationWorkflow, workflow_id)
        if workflow.pause_id != decision.pause_id:
            raise conflict("workflow_pause_changed", "Reload the workflow before deciding.")
        if decision.decision == "cancel":
            if workflow.initiated_by != self.scope.user_id and role == Role.AUTHOR:
                raise denied()
            workflow.state = "cancelled"
        else:
            if workflow.state != "awaiting_clarification":
                raise conflict(
                    "workflow_transition_invalid", "The workflow is not awaiting clarification."
                )
            previous = self.scope.get(RequirementRevision, workflow.requirement_revision_id)
            revision = self.scope.get(
                RequirementRevision, decision.clarified_requirement_revision_id
            )
            if revision.requirement_id != previous.requirement_id:
                raise missing()
            if (
                revision.revision_number <= previous.revision_number
                or revision.id != self.latest(previous.requirement_id).id
            ):
                raise conflict(
                    "clarification_revision_required",
                    "Provide the latest newer requirement revision.",
                )
            workflow.requirement_revision_id = revision.id
            workflow.state = "queued"
            self.enqueue(workflow)
        workflow.pause_id = None
        self.scope.audit("generation.decision", workflow.id, decision=decision.decision)
        return workflow


def pause(workflow, state):
    workflow.state = state
    workflow.pause_id = uuid4()
