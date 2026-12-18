import hashlib
import json
from datetime import UTC, timedelta
from uuid import uuid4

from sqlalchemy import select

from qa_agent.application.common import ProjectAccess, require_version
from qa_agent.application.knowledge import redact
from qa_agent.domain.catalog import EDITORS, REVIEWERS, ReviewState, Role
from qa_agent.domain.errors import Problem, conflict, missing
from qa_agent.domain.jira import JiraMapping, JiraResult
from qa_agent.integrations.jira_cloud import jira_url
from qa_agent.persistence.execution_models import Attempt
from qa_agent.persistence.jira_models import (
    JiraConnection,
    JiraDraft,
    JiraDraftRevision,
    JiraSubmission,
)
from qa_agent.persistence.models import IdempotencyRecord, Review, now

ADMIN = frozenset({Role.ADMIN})
HOLD_STATES = ("queued", "submitting", "outcome_unknown", "created")


def digest(destination, fields):
    return hashlib.sha256(
        json.dumps(
            {"destination": destination, "fields": fields},
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def aware(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


class Jira:
    def __init__(self, scope: ProjectAccess, cloud=None):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id
        self.cloud = cloud

    def _connection(self):
        return self.db.scalar(select(JiraConnection).where(JiraConnection.project_id == self.pid))

    def current(self):
        connection = self._connection()
        if connection is None:
            raise Problem(409, "jira_connection_missing", "Configure Jira for this project.")
        return connection

    def configure(self, data, version):
        self.scope.require(ADMIN, write=True)
        if data.site not in self.cloud.sites:
            raise Problem(422, "jira_site_unconfigured", "Select a deployment-approved Jira site.")
        connection = self._connection()
        if connection is None:
            connection = JiraConnection(project_id=self.pid, **data.model_dump())
            self.db.add(connection)
            self.db.flush()
        else:
            require_version(connection, version)
            for key, value in data.model_dump().items():
                setattr(connection, key, value)
            connection.edit_version += 1
        self.scope.audit("jira.mapping_saved", connection.id, site=connection.site)
        return connection

    @staticmethod
    def mapping(connection):
        return JiraMapping(
            site=connection.site,
            project_key=connection.project_key,
            issue_type_id=connection.issue_type_id,
        )

    def issue(self, key):
        self.scope.require()
        return self.cloud.read_issue(self.mapping(self.current()), key)

    def versions(self, draft_id):
        return select(JiraDraftRevision).where(
            JiraDraftRevision.project_id == self.pid,
            JiraDraftRevision.draft_id == draft_id,
        )

    def latest(self, draft_id):
        return self.db.scalar(
            self.versions(draft_id).order_by(JiraDraftRevision.version.desc()).limit(1)
        )

    def save(self, content, draft_id=None, *, version=None):
        self.scope.require(EDITORS, write=True)
        mapping = self.current()
        if draft_id is None:
            attempt = self.scope.get(Attempt, content.attempt_id)
            if attempt.status not in {"failed", "errored"}:
                raise conflict(
                    "attempt_not_failed", "Draft a bug from a failed or errored attempt."
                )
            draft = JiraDraft(project_id=self.pid, attempt_id=attempt.id)
            self.db.add(draft)
            self.db.flush()
            number = 1
        else:
            draft = self.scope.get(JiraDraft, draft_id)
            require_version(draft, version)
            self._no_open_submission(draft.id)
            attempt = self.scope.get(Attempt, draft.attempt_id)
            number = self.latest(draft.id).version + 1
            draft.edit_version += 1
        identifier = uuid4()
        label = f"qa-submission-{identifier.hex}"
        destination = self.mapping(mapping).model_dump()
        lines = [
            f"QA attempt {attempt.id} reported {attempt.status}.",
            "Expected result",
            redact(content.expected_result),
            "Observed result",
            redact(content.observed_result),
            "Reproduction steps",
        ]
        lines.extend(f"{i}. {redact(step)}" for i, step in enumerate(content.reproduction_steps, 1))
        fields = {
            "project": {"key": mapping.project_key},
            "issuetype": {"id": mapping.issue_type_id},
            "summary": redact(content.summary),
            "description": {
                "type": "doc",
                "version": 1,
                "content": [
                    paragraph(part.strip())
                    for line in lines
                    for part in line.splitlines()
                    if part.strip()
                ],
            },
            "labels": [label],
        }
        revision = JiraDraftRevision(
            id=identifier,
            project_id=self.pid,
            draft_id=draft.id,
            version=number,
            author_id=self.scope.user_id,
            mapping_version=mapping.edit_version,
            destination=destination,
            fields=fields,
            payload_sha256=digest(destination, fields),
            correlation_label=label,
        )
        self.db.add(revision)
        self.db.flush()
        self.scope.audit("jira.draft_saved", draft.id, revision_id=str(revision.id))
        return draft, revision

    def _no_open_submission(self, draft_id):
        existing = self.db.scalar(
            select(JiraSubmission.id)
            .join(
                JiraDraftRevision,
                JiraDraftRevision.id == JiraSubmission.draft_revision_id,
            )
            .where(
                JiraSubmission.project_id == self.pid,
                JiraDraftRevision.draft_id == draft_id,
                JiraSubmission.state.in_(HOLD_STATES),
            )
            .limit(1)
        )
        if existing:
            raise conflict(
                "jira_submission_exists", "Resolve or view the existing submission for this draft."
            )

    def eligible(self, revision):
        connection = self.current()
        if (
            revision.mapping_version != connection.edit_version
            or revision.destination != self.mapping(connection).model_dump()
            or revision.payload_sha256 != digest(revision.destination, revision.fields)
        ):
            raise conflict(
                "jira_draft_changed", "Create a draft revision for the current Jira mapping."
            )
        if self.latest(revision.draft_id).id != revision.id:
            raise conflict("jira_revision_superseded", "Choose the latest Jira draft revision.")

    def request_review(self, target):
        self.scope.require(EDITORS, write=True)
        revision = self.scope.get(JiraDraftRevision, target)
        self.eligible(revision)
        if self.db.scalar(select(Review.id).where(Review.jira_draft_revision_id == target)):
            raise conflict("review_exists", "A review already exists for this exact draft.")
        review = Review(
            project_id=self.pid, requested_by=self.scope.user_id, jira_draft_revision_id=target
        )
        self.db.add(review)
        self.db.flush()
        self.scope.audit("jira.review_requested", review.id, draft_revision_id=str(target))
        return review

    def decide(self, review_id, data, version):
        self.scope.require(REVIEWERS, write=True)
        review = self.scope.get(Review, review_id)
        require_version(review, version)
        if review.state != ReviewState.PENDING:
            raise conflict("review_terminal", "This review already has a decision.")
        revision = self.scope.get(JiraDraftRevision, review.jira_draft_revision_id)
        if data.decision == "approve":
            self.eligible(revision)
            review.expires_at = now() + timedelta(hours=24)
        review.state = ReviewState.APPROVED if data.decision == "approve" else ReviewState.REJECTED
        review.decided_by = self.scope.user_id
        review.decided_at = now()
        review.rationale = data.rationale
        review.edit_version += 1
        self.scope.audit(
            "jira.review_decided",
            review.id,
            decision=data.decision,
            payload_sha256=revision.payload_sha256,
        )
        return review

    @staticmethod
    def require_approval(review):
        if (
            review is None
            or review.state != ReviewState.APPROVED
            or not review.expires_at
            or aware(review.expires_at) <= now()
        ):
            raise conflict(
                "jira_approval_required", "Obtain unexpired human approval for this exact revision."
            )

    def submit(self, revision_id, draft_id=None, key=None):
        self.scope.require(REVIEWERS, write=True)
        revision = self.scope.get(JiraDraftRevision, revision_id)
        if draft_id is not None and draft_id != revision.draft_id:
            raise missing()
        request_hash = hashlib.sha256(str(revision.id).encode()).hexdigest()
        if key is not None:
            previous = self.db.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.project_id == self.pid,
                    IdempotencyRecord.user_id == self.scope.user_id,
                    IdempotencyRecord.operation == "jira_submit",
                    IdempotencyRecord.key == key,
                )
            )
            if previous is not None:
                if aware(previous.expires_at) > now():
                    if previous.request_hash != request_hash:
                        raise conflict(
                            "idempotency_conflict", "This key identifies another Jira revision."
                        )
                    return self.scope.get(JiraSubmission, previous.resource_id)
                self.db.delete(previous)
                self.db.flush()
        existing = self.db.scalar(
            select(JiraSubmission).where(
                JiraSubmission.project_id == self.pid,
                JiraSubmission.draft_revision_id == revision.id,
            )
        )
        row = existing
        if row is None:
            self.eligible(revision)
            review = self.db.scalar(
                select(Review).where(Review.jira_draft_revision_id == revision.id)
            )
            self.require_approval(review)
            self._no_open_submission(revision.draft_id)
            row = JiraSubmission(
                project_id=self.pid,
                draft_revision_id=revision.id,
                review_id=review.id,
                submitted_by=self.scope.user_id,
                payload_sha256=revision.payload_sha256,
            )
            self.db.add(row)
            self.db.flush()
            self.scope.audit("jira.submission_queued", row.id, draft_revision_id=str(revision.id))
        if key is not None:
            self.db.add(
                IdempotencyRecord(
                    project_id=self.pid,
                    user_id=self.scope.user_id,
                    operation="jira_submit",
                    key=key,
                    request_hash=request_hash,
                    resource_id=row.id,
                    response_status=202,
                    response={"id": str(row.id)},
                    expires_at=now() + timedelta(hours=24),
                )
            )
        return row

    def result(self, row):
        revision = self.scope.get(JiraDraftRevision, row.draft_revision_id)
        mapping = JiraMapping.model_validate(revision.destination)
        return JiraResult(
            id=row.id,
            draft_revision_id=revision.id,
            state=row.state,
            issue_key=row.issue_key,
            issue_url=jira_url(mapping, row.issue_key) if row.issue_key else None,
            error_code=row.error_code,
        )

    def reconcile(self, submission_id):
        self.scope.require(REVIEWERS, write=True)
        row = self.scope.get(JiraSubmission, submission_id)
        if row.state != "outcome_unknown":
            return row
        revision = self.scope.get(JiraDraftRevision, row.draft_revision_id)
        mapping = JiraMapping.model_validate(revision.destination)
        match = self.cloud.reconcile(mapping, revision.correlation_label)
        if match is not None:
            row.state, row.issue_key, row.error_code = "created", match, None
            row.finished_at = now()
            self.scope.audit("jira.submission_reconciled", row.id, issue_key=match)
        return row
