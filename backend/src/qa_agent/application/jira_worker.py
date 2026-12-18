import logging
from dataclasses import dataclass
from datetime import timedelta
from time import sleep
from uuid import UUID, uuid4

from sqlalchemy import select

from qa_agent.application.common import ProjectAccess
from qa_agent.application.jira import Jira
from qa_agent.config import Settings
from qa_agent.domain.catalog import REVIEWERS
from qa_agent.domain.errors import Problem, denied
from qa_agent.domain.jira import JiraMapping
from qa_agent.integrations.jira_cloud import JiraCloud
from qa_agent.persistence.database import create_sessions
from qa_agent.persistence.jira_models import JiraDraftRevision, JiraSubmission
from qa_agent.persistence.models import Review, User, now

LEASE = timedelta(minutes=3)
log = logging.getLogger("qa_agent.jira_worker")


@dataclass(frozen=True)
class ApprovedWork:
    id: UUID
    mapping: JiraMapping
    fields: dict


class JiraWorker:
    def __init__(self, sessions, cloud):
        self.sessions = sessions
        self.cloud = cloud

    def _claim(self):
        with self.sessions.begin() as db:
            expired = db.scalars(
                select(JiraSubmission)
                .where(
                    JiraSubmission.state == "submitting",
                    JiraSubmission.lease_expires_at <= now(),
                )
                .limit(20)
                .with_for_update(skip_locked=True)
            ).all()
            for row in expired:
                row.state, row.error_code = "outcome_unknown", "jira_worker_interrupted"
                row.lease_expires_at, row.finished_at = None, now()
                ProjectAccess(db, row.project_id, row.submitted_by, uuid4()).audit(
                    "jira.submission_outcome_unknown",
                    row.id,
                )
            row = db.scalar(
                select(JiraSubmission)
                .where(
                    JiraSubmission.state == "queued",
                )
                .order_by(JiraSubmission.created_at, JiraSubmission.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if row is None:
                return None
            scope = ProjectAccess(db, row.project_id, row.submitted_by, uuid4())
            service = Jira(scope, self.cloud)
            try:
                scope.require(REVIEWERS, write=True)
                actor = db.get(User, row.submitted_by)
                if actor is None or actor.disabled_at is not None:
                    raise denied()
                revision = scope.get(JiraDraftRevision, row.draft_revision_id)
                service.eligible(revision)
                review = scope.get(Review, row.review_id)
                service.require_approval(review)
                if (
                    review.jira_draft_revision_id != revision.id
                    or row.payload_sha256 != revision.payload_sha256
                ):
                    raise Problem(
                        409,
                        "jira_draft_changed",
                        "The draft no longer matches the approved payload.",
                    )
            except Problem as exc:
                row.state, row.error_code, row.finished_at = "failed", exc.code, now()
                scope.audit("jira.submission_blocked", row.id, code=exc.code)
                return False
            row.state, row.lease_expires_at = "submitting", now() + LEASE
            scope.audit("jira.submission_started", row.id)
            return ApprovedWork(
                row.id, JiraMapping.model_validate(revision.destination), revision.fields
            )

    def tick(self):
        job = self._claim()
        if job is None:
            return False
        if job is False:
            return True
        # Persist the in-flight state before sending a single external create request.
        outcome = self.cloud.submit(
            job.mapping,
            job.fields,
            confirm_dispatch=lambda: self._confirm_dispatch(job),
        )
        with self.sessions.begin() as db:
            row = db.scalar(
                select(JiraSubmission)
                .where(
                    JiraSubmission.id == job.id,
                    JiraSubmission.state == "submitting",
                    JiraSubmission.lease_expires_at > now(),
                )
                .with_for_update()
            )
            if row is not None:
                row.state, row.issue_key, row.error_code = (
                    outcome.state,
                    outcome.key,
                    outcome.error_code,
                )
                row.lease_expires_at, row.finished_at = None, now()
                ProjectAccess(db, row.project_id, row.submitted_by, uuid4()).audit(
                    "jira.submission_finished",
                    row.id,
                    state=row.state,
                    code=row.error_code,
                )
                log.info("jira_submission_finished id=%s state=%s", row.id, row.state)
        return True

    def _confirm_dispatch(self, job):
        with self.sessions.begin() as db:
            row = db.scalar(
                select(JiraSubmission).where(
                    JiraSubmission.id == job.id,
                    JiraSubmission.state == "submitting",
                    JiraSubmission.lease_expires_at > now(),
                )
            )
            if row is None:
                raise Problem(409, "jira_claim_expired", "The submission is no longer claimed.")
            scope = ProjectAccess(db, row.project_id, row.submitted_by, uuid4())
            scope.require(REVIEWERS)
            actor = db.get(User, row.submitted_by)
            if actor is None or actor.disabled_at is not None:
                raise denied()
            service = Jira(scope)
            revision = scope.get(JiraDraftRevision, row.draft_revision_id)
            service.eligible(revision)
            review = scope.get(Review, row.review_id)
            service.require_approval(review)
            if (
                review.jira_draft_revision_id != revision.id
                or row.payload_sha256 != revision.payload_sha256
            ):
                raise Problem(
                    409, "jira_draft_changed", "The draft no longer matches the approved payload."
                )


def main():
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    settings = Settings()
    if not settings.jira_sites:
        raise SystemExit("Configure QA_JIRA_SITES before starting the Jira worker.")
    sessions = create_sessions(settings.database_url.get_secret_value())
    cloud = JiraCloud(settings.jira_sites)
    try:
        worker = JiraWorker(sessions, cloud)
        while True:
            if not worker.tick():
                sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        cloud.close()
        sessions.kw["bind"].dispose()


if __name__ == "__main__":
    main()
