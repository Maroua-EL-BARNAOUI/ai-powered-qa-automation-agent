from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from qa_agent.domain.catalog import Category, Priority, ReviewState, Role

JSON_VALUE = JSON().with_variant(JSONB(), "postgresql")


def now() -> datetime:
    return datetime.now(UTC)


def allowed(column: str, values: type, name: str) -> CheckConstraint:
    literals = ", ".join(f"'{member.value}'" for member in values)
    return CheckConstraint(f"{column} IN ({literals})", name=name)


def scoped(target: str, local: str, *, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["project_id", local],
        [f"{target}.project_id", f"{target}.id"],
        name=name,
    )


class Base(DeclarativeBase):
    pass


class Record:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Scoped(Record):
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))


class User(Record, Base):
    __tablename__ = "users"
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_identity"),)

    issuer: Mapped[str] = mapped_column(String(512))
    subject: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(160))
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Project(Record, Base):
    __tablename__ = "projects"

    slug: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(160))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Member(Scoped, Base):
    __tablename__ = "project_members"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", name="uq_project_member"),
        Index("ix_members_user_project", "user_id", "project_id"),
        allowed("role", Role, "ck_member_role"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(24))


class CatalogRecord(Scoped):
    key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(160))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edit_version: Mapped[int] = mapped_column(default=1)


class Feature(CatalogRecord, Base):
    __tablename__ = "features"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_feature_scope"),
        UniqueConstraint("project_id", "key", name="uq_feature_key"),
    )


class Suite(CatalogRecord, Base):
    __tablename__ = "suites"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_suite_scope"),
        UniqueConstraint("project_id", "key", name="uq_suite_key"),
    )


class Case(Scoped, Base):
    __tablename__ = "test_cases"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_case_scope"),
        UniqueConstraint("project_id", "key", name="uq_case_key"),
    )

    key: Mapped[str] = mapped_column(String(64))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edit_version: Mapped[int] = mapped_column(default=1)


class Revision(Scoped, Base):
    __tablename__ = "test_case_revisions"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_revision_scope"),
        UniqueConstraint("project_id", "case_id", "id", name="uq_revision_case_scope"),
        UniqueConstraint("case_id", "revision_number", name="uq_case_revision"),
        scoped("test_cases", "case_id", name="fk_revision_case"),
        scoped("features", "feature_id", name="fk_revision_feature"),
        CheckConstraint("revision_number > 0", name="ck_revision_number"),
        CheckConstraint("origin IN ('manual', 'import', 'generated')", name="ck_revision_origin"),
        scoped("workflow_instances", "generation_workflow_id", name="fk_revision_generation"),
        scoped(
            "requirement_revisions",
            "source_requirement_revision_id",
            name="fk_revision_source_requirement",
        ),
        allowed("priority", Priority, "ck_priority"),
        allowed("category", Category, "ck_category"),
    )

    case_id: Mapped[UUID]
    feature_id: Mapped[UUID]
    revision_number: Mapped[int]
    description: Mapped[str] = mapped_column(Text)
    preconditions: Mapped[str] = mapped_column(Text)
    expected_result: Mapped[str] = mapped_column(Text)
    priority: Mapped[str] = mapped_column(String(12))
    category: Mapped[str] = mapped_column(String(12))
    author_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    origin: Mapped[str] = mapped_column(String(12))
    generation_workflow_id: Mapped[UUID | None]
    source_requirement_revision_id: Mapped[UUID | None]
    source_quote: Mapped[str | None] = mapped_column(Text)


class TestStep(Scoped, Base):
    __tablename__ = "test_steps"
    __table_args__ = (
        UniqueConstraint("case_revision_id", "position", name="uq_step_position"),
        scoped("test_case_revisions", "case_revision_id", name="fk_step_revision"),
        CheckConstraint("position > 0", name="ck_step_position"),
    )

    case_revision_id: Mapped[UUID]
    position: Mapped[int]
    instruction: Mapped[str] = mapped_column(Text)
    expected_result: Mapped[str | None] = mapped_column(Text)


class SuiteCase(Scoped, Base):
    __tablename__ = "suite_cases"
    __table_args__ = (
        UniqueConstraint("suite_id", "case_id", name="uq_suite_case"),
        scoped("suites", "suite_id", name="fk_suite_case_suite"),
        scoped("test_cases", "case_id", name="fk_suite_case_case"),
        Index("ix_suite_cases_case", "case_id"),
    )

    suite_id: Mapped[UUID]
    case_id: Mapped[UUID]


class Review(Scoped, Base):
    __tablename__ = "reviews"
    __table_args__ = (
        UniqueConstraint("case_revision_id", name="uq_review_revision"),
        UniqueConstraint("automation_binding_id", name="uq_review_binding"),
        UniqueConstraint("jira_draft_revision_id", name="uq_review_jira_revision"),
        scoped("test_case_revisions", "case_revision_id", name="fk_review_revision"),
        scoped("automation_bindings", "automation_binding_id", name="fk_review_binding"),
        scoped("jira_draft_revisions", "jira_draft_revision_id", name="fk_review_jira_revision"),
        CheckConstraint(
            "num_nonnulls(case_revision_id, automation_binding_id, jira_draft_revision_id) = 1",
            name="ck_review_single_target",
        ),
        allowed("state", ReviewState, "ck_review_state"),
        CheckConstraint(
            "(state = 'pending' AND decided_by IS NULL AND decided_at IS NULL)"
            " OR (state <> 'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="ck_review_decision",
        ),
        Index("ix_reviews_project_state", "project_id", "state", "id"),
    )

    case_revision_id: Mapped[UUID | None]
    automation_binding_id: Mapped[UUID | None]
    jira_draft_revision_id: Mapped[UUID | None]
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(String(12), default=ReviewState.PENDING.value)
    decided_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rationale: Mapped[str | None] = mapped_column(Text)
    edit_version: Mapped[int] = mapped_column(default=1)


class ImportBatch(Scoped, Base):
    __tablename__ = "import_batches"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_import_scope"),
        CheckConstraint("state IN ('valid', 'invalid', 'committed')", name="ck_batch_state"),
        CheckConstraint("row_count > 0 AND error_count >= 0 AND error_count <= row_count"),
    )

    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    file_name: Mapped[str] = mapped_column(String(255))
    checksum: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(12))
    row_count: Mapped[int]
    error_count: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    result: Mapped[dict | None] = mapped_column(JSON_VALUE)


class ImportRow(Scoped, Base):
    __tablename__ = "import_rows"
    __table_args__ = (
        UniqueConstraint("import_batch_id", "row_number", name="uq_import_row"),
        scoped("import_batches", "import_batch_id", name="fk_import_row_batch"),
        CheckConstraint("row_number > 1", name="ck_import_row_number"),
    )

    import_batch_id: Mapped[UUID]
    row_number: Mapped[int]
    draft: Mapped[dict | None] = mapped_column(JSON_VALUE)
    errors: Mapped[list] = mapped_column(JSON_VALUE)
    observed_revision_id: Mapped[UUID | None]
    observed_feature_id: Mapped[UUID | None]
    observed_suite_id: Mapped[UUID | None]


class IdempotencyRecord(Scoped, Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("project_id", "user_id", "operation", "key", name="uq_idempotency"),
        Index("ix_idempotency_expiry", "expires_at"),
    )

    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    operation: Mapped[str] = mapped_column(String(40))
    key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[UUID]
    response_status: Mapped[int] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(JSON_VALUE)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditEvent(Scoped, Base):
    __tablename__ = "audit_events"
    __table_args__ = (Index("ix_audit_project_time", "project_id", "created_at"),)

    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(64))
    resource_id: Mapped[UUID]
    request_id: Mapped[UUID]
    details: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
