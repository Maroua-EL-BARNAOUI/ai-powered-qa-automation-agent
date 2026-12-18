from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from qa_agent.persistence.models import JSON_VALUE, Base, Scoped, scoped


class Requirement(Scoped, Base):
    __tablename__ = "requirements"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_requirement_scope"),
        UniqueConstraint("project_id", "key", name="uq_requirement_key"),
    )

    key: Mapped[str] = mapped_column(String(64))
    edit_version: Mapped[int] = mapped_column(default=1)


class RequirementRevision(Scoped, Base):
    __tablename__ = "requirement_revisions"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_requirement_revision_scope"),
        UniqueConstraint(
            "requirement_id", "revision_number", name="uq_requirement_revision_number"
        ),
        scoped("requirements", "requirement_id", name="fk_requirement_revision_requirement"),
        CheckConstraint("revision_number > 0", name="ck_requirement_revision_number"),
    )

    requirement_id: Mapped[UUID]
    revision_number: Mapped[int]
    title: Mapped[str] = mapped_column(String(160))
    text: Mapped[str] = mapped_column(Text)
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))


class Criterion(Scoped, Base):
    __tablename__ = "acceptance_criteria"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_criterion_scope"),
        UniqueConstraint("requirement_revision_id", "key", name="uq_requirement_criterion_key"),
        scoped(
            "requirement_revisions",
            "requirement_revision_id",
            name="fk_criterion_requirement_revision",
        ),
    )

    requirement_revision_id: Mapped[UUID]
    key: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text)


class CriterionLink(Scoped, Base):
    __tablename__ = "criterion_case_links"
    __table_args__ = (
        UniqueConstraint("criterion_id", "case_revision_id", name="uq_criterion_case_link"),
        scoped("acceptance_criteria", "criterion_id", name="fk_link_criterion"),
        scoped("test_case_revisions", "case_revision_id", name="fk_link_case_revision"),
        Index("ix_criterion_links_case_revision", "case_revision_id"),
    )

    criterion_id: Mapped[UUID]
    case_revision_id: Mapped[UUID]


class GenerationWorkflow(Scoped, Base):
    __tablename__ = "workflow_instances"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_generation_scope"),
        scoped(
            "requirement_revisions", "requirement_revision_id", name="fk_generation_requirement"
        ),
        scoped("features", "feature_id", name="fk_generation_feature"),
        scoped("suites", "suite_id", name="fk_generation_suite"),
        CheckConstraint(
            "state IN ('queued','running','awaiting_clarification','awaiting_review','completed','cancelled','failed')",
            name="ck_generation_state",
        ),
    )

    requirement_revision_id: Mapped[UUID]
    feature_id: Mapped[UUID]
    suite_id: Mapped[UUID | None]
    initiated_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(String(24), default="queued")
    pause_id: Mapped[UUID | None]
    error_code: Mapped[str | None] = mapped_column(String(64))
    model_id: Mapped[str | None] = mapped_column(String(128))


class RequirementAnalysis(Scoped, Base):
    __tablename__ = "requirement_analyses"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_requirement_analysis_scope"),
        scoped("workflow_instances", "workflow_id", name="fk_requirement_analysis_workflow"),
        scoped(
            "requirement_revisions",
            "requirement_revision_id",
            name="fk_requirement_analysis_revision",
        ),
        UniqueConstraint(
            "workflow_id", "requirement_revision_id", name="uq_workflow_analysis_revision"
        ),
    )

    workflow_id: Mapped[UUID]
    requirement_revision_id: Mapped[UUID]
    assessment: Mapped[dict] = mapped_column(JSON_VALUE)


class GenerationJob(Scoped, Base):
    __tablename__ = "generation_jobs"
    __table_args__ = (
        scoped("workflow_instances", "workflow_id", name="fk_generation_job_workflow"),
        scoped(
            "requirement_revisions", "requirement_revision_id", name="fk_generation_job_requirement"
        ),
        UniqueConstraint("workflow_id", "requirement_revision_id", name="uq_workflow_job_revision"),
        Index("ix_generation_job_claim", "state", "lease_expires_at"),
        CheckConstraint("state IN ('queued','running','finished')", name="ck_generation_job_state"),
    )

    workflow_id: Mapped[UUID]
    requirement_revision_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(12), default="queued")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
