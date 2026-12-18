from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from qa_agent.persistence.models import JSON_VALUE, Base, Scoped, scoped


class JiraConnection(Scoped, Base):
    __tablename__ = "jira_connections"
    __table_args__ = (UniqueConstraint("project_id", name="uq_jira_configuration_project"),)

    site: Mapped[str] = mapped_column(String(63))
    project_key: Mapped[str] = mapped_column(String(15))
    issue_type_id: Mapped[str] = mapped_column(String(12))
    edit_version: Mapped[int] = mapped_column(default=1)


class JiraDraft(Scoped, Base):
    __tablename__ = "jira_drafts"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_jira_draft_scope"),
        scoped("attempts", "attempt_id", name="fk_jira_draft_attempt"),
    )

    attempt_id: Mapped[UUID]
    edit_version: Mapped[int] = mapped_column(default=1)


class JiraDraftRevision(Scoped, Base):
    __tablename__ = "jira_draft_revisions"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_jira_draft_revision_scope"),
        UniqueConstraint("draft_id", "version", name="uq_jira_draft_version"),
        scoped("jira_drafts", "draft_id", name="fk_jira_revision_draft"),
        CheckConstraint("version > 0", name="ck_jira_draft_version"),
    )

    draft_id: Mapped[UUID]
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int]
    mapping_version: Mapped[int]
    destination: Mapped[dict] = mapped_column(JSON_VALUE)
    fields: Mapped[dict] = mapped_column(JSON_VALUE)
    payload_sha256: Mapped[str] = mapped_column(String(64))
    correlation_label: Mapped[str] = mapped_column(String(52), unique=True)


class JiraSubmission(Scoped, Base):
    __tablename__ = "jira_submissions"
    __table_args__ = (
        scoped("jira_draft_revisions", "draft_revision_id", name="fk_jira_submission_revision"),
        UniqueConstraint("draft_revision_id", name="uq_jira_submission_revision"),
        Index("ix_jira_submit_state_lease", "state", "lease_expires_at"),
        CheckConstraint(
            "state IN ('queued','submitting','created','failed','outcome_unknown')",
            name="ck_jira_submission_state",
        ),
    )

    draft_revision_id: Mapped[UUID]
    review_id: Mapped[UUID] = mapped_column(
        ForeignKey("reviews.id", name="fk_jira_submission_review")
    )
    submitted_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16), default="queued")
    issue_key: Mapped[str | None] = mapped_column(String(32))
    error_code: Mapped[str | None] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
