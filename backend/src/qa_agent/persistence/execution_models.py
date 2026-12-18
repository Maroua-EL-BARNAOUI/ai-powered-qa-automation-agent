from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from qa_agent.persistence.models import JSON_VALUE, Base, Scoped, scoped


class Environment(Scoped, Base):
    __tablename__ = "environments"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_environment_scope"),
        UniqueConstraint("project_id", "slug", name="uq_environment_slug"),
    )

    slug: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    enabled: Mapped[bool] = mapped_column(default=True)
    edit_version: Mapped[int] = mapped_column(default=1)


class EnvironmentRevision(Scoped, Base):
    __tablename__ = "environment_revisions"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_env_revision_scope"),
        UniqueConstraint("environment_id", "revision_number", name="uq_env_revision_number"),
        scoped("environments", "environment_id", name="fk_env_revision_environment"),
        CheckConstraint("revision_number > 0", name="ck_env_revision_number"),
    )

    environment_id: Mapped[UUID]
    revision_number: Mapped[int]
    target: Mapped[str] = mapped_column(String(32))
    origin: Mapped[str] = mapped_column(String(128))
    browser: Mapped[str] = mapped_column(String(16), default="chromium")


class Binding(Scoped, Base):
    __tablename__ = "automation_bindings"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_binding_scope"),
        UniqueConstraint("project_id", "case_revision_id", "id", name="uq_binding_revision_scope"),
        UniqueConstraint("case_revision_id", "binding_version", name="uq_binding_version"),
        scoped("test_case_revisions", "case_revision_id", name="fk_binding_revision"),
        CheckConstraint("binding_version > 0", name="ck_binding_version"),
    )

    case_revision_id: Mapped[UUID]
    binding_version: Mapped[int]
    creator_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    spec: Mapped[dict] = mapped_column(JSON_VALUE)


class Run(Scoped, Base):
    __tablename__ = "runs"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_run_scope"),
        scoped(
            "environment_revisions", "environment_revision_id", name="fk_run_environment_revision"
        ),
        CheckConstraint(
            "state IN ('queued', 'running', 'completed', 'cancelled', 'interrupted')",
            name="ck_run_state",
        ),
        Index("ix_runs_project_state", "project_id", "state", "id"),
    )

    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    environment_revision_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(16), default="queued")
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancellation_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunItem(Scoped, Base):
    __tablename__ = "run_items"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_run_item_scope"),
        UniqueConstraint("project_id", "run_id", "id", name="uq_run_item_run_scope"),
        UniqueConstraint("run_id", "case_id", name="uq_run_case"),
        scoped("runs", "run_id", name="fk_run_item_run"),
        ForeignKeyConstraint(
            ["project_id", "case_id", "case_revision_id"],
            [
                "test_case_revisions.project_id",
                "test_case_revisions.case_id",
                "test_case_revisions.id",
            ],
            name="fk_run_item_case_revision",
        ),
        ForeignKeyConstraint(
            ["project_id", "case_revision_id", "binding_id"],
            [
                "automation_bindings.project_id",
                "automation_bindings.case_revision_id",
                "automation_bindings.id",
            ],
            name="fk_run_item_binding",
        ),
        CheckConstraint("disposition IN ('skipped', 'cancelled')", name="ck_run_item_disposition"),
    )

    run_id: Mapped[UUID]
    case_id: Mapped[UUID]
    case_revision_id: Mapped[UUID]
    binding_id: Mapped[UUID]
    priority: Mapped[str] = mapped_column(String(12))
    disposition: Mapped[str | None] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(64))


class Attempt(Scoped, Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_attempt_scope"),
        UniqueConstraint("run_item_id", "attempt_number", name="uq_attempt_number"),
        scoped("run_items", "run_item_id", name="fk_attempt_run_item"),
        CheckConstraint("attempt_number > 0 AND duration_ms >= 0", name="ck_attempt_time"),
        CheckConstraint(
            "status IN ('running', 'passed', 'failed', 'errored', 'incomplete')",
            name="ck_attempt_state",
        ),
    )

    run_item_id: Mapped[UUID]
    attempt_number: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(16), default="running")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    duration_ms: Mapped[int] = mapped_column(default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)
    capture_errors: Mapped[list] = mapped_column(JSON_VALUE, default=list)


class StepResult(Scoped, Base):
    __tablename__ = "step_results"
    __table_args__ = (
        UniqueConstraint("attempt_id", "position", name="uq_step_result_position"),
        scoped("attempts", "attempt_id", name="fk_step_result_attempt"),
        CheckConstraint("position > 0 AND duration_ms >= 0", name="ck_step_result_time"),
        CheckConstraint("status IN ('passed', 'failed', 'errored')", name="ck_step_result_state"),
    )

    attempt_id: Mapped[UUID]
    position: Mapped[int]
    action: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(12))
    duration_ms: Mapped[int]
    detail: Mapped[str | None] = mapped_column(Text)


class Artifact(Scoped, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("attempt_id", "kind", name="uq_attempt_artifact_kind"),
        scoped("attempts", "attempt_id", name="fk_artifact_attempt"),
        CheckConstraint("byte_size > 0", name="ck_artifact_size"),
    )

    attempt_id: Mapped[UUID]
    kind: Mapped[str] = mapped_column(String(16))
    storage_key: Mapped[str] = mapped_column(String(64), unique=True)
    media_type: Mapped[str] = mapped_column(String(64))
    byte_size: Mapped[int]
    checksum: Mapped[str] = mapped_column(String(64))


class RunJob(Scoped, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("run_id", name="uq_run_job"),
        scoped("runs", "run_id", name="fk_job_run"),
        Index("ix_jobs_state_lease", "state", "lease_expires_at"),
        CheckConstraint("state IN ('queued', 'running', 'finished')", name="ck_run_job_state"),
        CheckConstraint("lease_generation >= 0", name="ck_job_generation"),
    )

    run_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(12), default="queued")
    lease_generation: Mapped[int] = mapped_column(default=0)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunCriterion(Scoped, Base):
    __tablename__ = "run_coverage_baseline"
    __table_args__ = (
        UniqueConstraint("project_id", "run_id", "criterion_id", name="uq_run_criterion_scope"),
        scoped("runs", "run_id", name="fk_baseline_run"),
        scoped("acceptance_criteria", "criterion_id", name="fk_baseline_criterion"),
    )

    run_id: Mapped[UUID]
    criterion_id: Mapped[UUID]
    design_covered: Mapped[bool]


class RunItemCriterion(Scoped, Base):
    __tablename__ = "run_item_criteria"
    __table_args__ = (
        UniqueConstraint("run_item_id", "criterion_id", name="uq_run_item_criterion"),
        ForeignKeyConstraint(
            ["project_id", "run_id", "run_item_id"],
            ["run_items.project_id", "run_items.run_id", "run_items.id"],
            name="fk_item_criterion_item",
        ),
        ForeignKeyConstraint(
            ["project_id", "run_id", "criterion_id"],
            [
                "run_coverage_baseline.project_id",
                "run_coverage_baseline.run_id",
                "run_coverage_baseline.criterion_id",
            ],
            name="fk_item_criterion_baseline",
        ),
    )

    run_id: Mapped[UUID]
    run_item_id: Mapped[UUID]
    criterion_id: Mapped[UUID]
