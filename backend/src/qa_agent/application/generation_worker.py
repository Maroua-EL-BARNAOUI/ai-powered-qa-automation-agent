import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from time import sleep
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import select

from qa_agent.application.catalog import Catalog
from qa_agent.application.common import ProjectAccess
from qa_agent.application.requirements import Requirements, pause
from qa_agent.config import Settings
from qa_agent.domain.catalog import EDITORS, CaseContent
from qa_agent.domain.errors import Problem
from qa_agent.integrations.llm import GenerationFailure, OpenAITestDesigner, TestDesigner
from qa_agent.persistence.database import create_sessions
from qa_agent.persistence.models import Feature, Suite, now
from qa_agent.persistence.requirement_models import (
    GenerationJob,
    GenerationWorkflow,
    RequirementAnalysis,
    RequirementRevision,
)

LEASE = timedelta(seconds=120)
SECRET = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----|\b(?:sk-(?:proj-)?|gh[pousr]_|github_pat_)[A-Za-z0-9_-]{20,}"
)
log = logging.getLogger("qa_agent.generation")


@dataclass(frozen=True)
class GenerationInput:
    job_id: UUID
    project_id: UUID
    workflow_id: UUID
    requirement_revision_id: UUID
    actor_id: UUID
    request_id: UUID
    content: dict
    criteria: dict[str, UUID]


def grounded(value: str, inputs: list[str]) -> bool:
    quote = " ".join(value.split())
    return (
        bool(quote)
        and len(quote) <= 1000
        and any(quote in " ".join(source.split()) for source in inputs)
    )


class GenerationWorker:
    def __init__(self, sessions, designer: TestDesigner):
        self.sessions = sessions
        self.designer = designer

    def claim(self):
        with self.sessions.begin() as db:
            expired = db.scalars(
                select(GenerationJob)
                .where(
                    GenerationJob.state == "running",
                    GenerationJob.lease_expires_at <= now(),
                )
                .limit(20)
                .with_for_update(skip_locked=True)
            ).all()
            for job in expired:
                workflow = db.get(GenerationWorkflow, job.workflow_id)
                job.state, job.lease_expires_at = "finished", None
                workflow.state, workflow.error_code = "failed", "generation_worker_interrupted"
            job = db.scalar(
                select(GenerationJob)
                .where(
                    GenerationJob.state == "queued",
                )
                .order_by(GenerationJob.created_at, GenerationJob.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            workflow = db.get(GenerationWorkflow, job.workflow_id)
            workflow.state, workflow.model_id = "running", self.designer.model_id
            job.state, job.lease_expires_at = "running", now() + LEASE
            request_id = uuid4()
            scope = ProjectAccess(db, job.project_id, workflow.initiated_by, request_id)
            try:
                scope.require(EDITORS)
                revision = scope.get(RequirementRevision, job.requirement_revision_id)
                criteria = Requirements(scope).criteria(revision.id)
            except Problem:
                workflow.state, workflow.error_code = "failed", "generation_permission_revoked"
                job.state, job.lease_expires_at = "finished", None
                return None
            return GenerationInput(
                job.id,
                job.project_id,
                workflow.id,
                revision.id,
                workflow.initiated_by,
                request_id,
                {
                    "title": revision.title,
                    "text": revision.text,
                    "acceptance_criteria": [
                        {"key": item.key, "description": item.description} for item in criteria
                    ],
                },
                {item.key: item.id for item in criteria},
            )

    def tick(self) -> bool:
        job = self.claim()
        if job is None:
            return False
        assessment = drafts = None
        try:
            parts = [
                job.content["text"],
                *(item["description"] for item in job.content["acceptance_criteria"]),
            ]
            if any(SECRET.search(value) for value in [job.content["title"], *parts]):
                raise GenerationFailure("potential_secret_in_requirement")
            assessment = self.designer.analyze(job.content)
            if (
                len(assessment.questions) > 12
                or len(assessment.criteria) > 12
                or any(
                    not item.question.strip() or len(item.question) > 1000
                    for item in assessment.questions
                )
                or any(
                    not item.description.strip() or len(item.description) > 1000
                    for item in assessment.criteria
                )
                or any(
                    not grounded(item.source_quote, parts)
                    for item in [*assessment.questions, *assessment.criteria]
                )
            ):
                assessment = None
                raise GenerationFailure("llm_output_ungrounded")
            if not any(question.blocking for question in assessment.questions):
                drafts = self.designer.generate(job.content, assessment)
                descriptions = set()
                for draft in drafts.cases:
                    signature = " ".join(draft.description.lower().split())
                    if (
                        not grounded(draft.source_quote, parts)
                        or set(draft.criterion_keys) - job.criteria.keys()
                        or len(set(draft.criterion_keys)) != len(draft.criterion_keys)
                        or signature in descriptions
                    ):
                        raise GenerationFailure("llm_output_ungrounded")
                    descriptions.add(signature)
            self.persist(job, assessment, drafts, error_code=None)
        except GenerationFailure as exc:
            self.persist(job, assessment, None, error_code=exc.code)
        except ValidationError:
            self.persist(job, assessment, None, error_code="llm_output_invalid")
        except Problem:
            self.persist(job, assessment, None, error_code="generation_target_unavailable")
        return True

    def persist(self, task, assessment, drafts, *, error_code):
        with self.sessions.begin() as db:
            scope = ProjectAccess(db, task.project_id, task.actor_id, task.request_id)
            try:
                scope.require(EDITORS, write=True)
            except Problem:
                assessment, drafts, error_code = None, None, "generation_permission_revoked"
            job = db.scalar(
                select(GenerationJob)
                .where(
                    GenerationJob.id == task.job_id,
                    GenerationJob.state == "running",
                    GenerationJob.lease_expires_at > now(),
                )
                .with_for_update()
            )
            if job is None:
                return
            workflow = db.get(GenerationWorkflow, task.workflow_id)
            if assessment is not None:
                db.add(
                    RequirementAnalysis(
                        project_id=task.project_id,
                        workflow_id=workflow.id,
                        requirement_revision_id=task.requirement_revision_id,
                        assessment=assessment.model_dump(mode="json"),
                    )
                )
            if error_code is not None:
                workflow.state, workflow.error_code = "failed", error_code
            elif drafts is None:
                pause(workflow, "awaiting_clarification")
            else:
                self.save_drafts(scope, workflow, task, drafts)
                pause(workflow, "awaiting_review")
            job.state, job.lease_expires_at = "finished", None
            scope.audit(
                "generation.processed", workflow.id, state=workflow.state, error_code=error_code
            )
            log.info("generation_processed workflow_id=%s state=%s", workflow.id, workflow.state)

    @staticmethod
    def save_drafts(scope, workflow, task, drafts):
        feature = scope.get(Feature, workflow.feature_id)
        suite = scope.get(Suite, workflow.suite_id) if workflow.suite_id else None
        if feature.archived_at is not None or (suite and suite.archived_at is not None):
            raise Problem(409, "archived_resource", "The generation target was archived.")
        catalog = Catalog(scope)
        for index, draft in enumerate(drafts.cases, 1):
            key = f"AI-{workflow.id.hex.upper()}-{index:02d}"
            content = CaseContent.model_validate(
                draft.model_dump(exclude={"source_quote", "criterion_keys"})
            )
            case, revision = catalog.save_case(
                key,
                workflow.feature_id,
                content,
                origin="generated",
                criterion_ids=[task.criteria[key] for key in draft.criterion_keys],
                provenance={
                    "generation_workflow_id": workflow.id,
                    "source_requirement_revision_id": task.requirement_revision_id,
                    "source_quote": draft.source_quote,
                },
            )
            if suite:
                catalog.membership(suite.id, case.id, add=True)
            catalog.request_review(revision.id)


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    if not settings.llm_api_key or not settings.llm_model:
        raise SystemExit(
            "Set QA_LLM_API_KEY and QA_LLM_MODEL before starting the generation worker."
        )
    sessions = create_sessions(settings.database_url.get_secret_value())
    designer = OpenAITestDesigner(settings.llm_api_key.get_secret_value(), settings.llm_model)
    try:
        worker = GenerationWorker(sessions, designer)
        while True:
            if not worker.tick():
                sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        designer.client.close()
        sessions.kw["bind"].dispose()


if __name__ == "__main__":
    main()
