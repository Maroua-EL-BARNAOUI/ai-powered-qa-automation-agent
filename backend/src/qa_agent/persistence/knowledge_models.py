from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from qa_agent.persistence.models import JSON_VALUE, Base, Scoped, scoped


class KnowledgeSource(Scoped, Base):
    __tablename__ = "knowledge_sources"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_knowledge_source_scope"),
        CheckConstraint(
            "kind IN ('document','requirement','test_case','report')", name="ck_knowledge_kind"
        ),
    )

    title: Mapped[str] = mapped_column(String(160))
    kind: Mapped[str] = mapped_column(String(16))
    active_version: Mapped[int | None]
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class KnowledgeRevision(Scoped, Base):
    __tablename__ = "knowledge_revisions"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_knowledge_revision_scope"),
        UniqueConstraint("source_id", "version", name="uq_knowledge_version"),
        scoped("knowledge_sources", "source_id", name="fk_knowledge_revision_source"),
        CheckConstraint("version > 0", name="ck_knowledge_version"),
        CheckConstraint("state IN ('queued','ready','failed')", name="ck_knowledge_revision_state"),
    )

    source_id: Mapped[UUID]
    version: Mapped[int]
    content: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    reference_id: Mapped[UUID | None]
    state: Mapped[str] = mapped_column(String(12), default="queued")
    error_code: Mapped[str | None] = mapped_column(String(64))


class KnowledgeChunk(Scoped, Base):
    __tablename__ = "knowledge_chunks"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_knowledge_chunk_scope"),
        UniqueConstraint("revision_id", "position", name="uq_knowledge_chunk_position"),
        scoped("knowledge_revisions", "revision_id", name="fk_knowledge_chunk_revision"),
    )

    revision_id: Mapped[UUID]
    position: Mapped[int]
    anchor: Mapped[str] = mapped_column(String(160))
    excerpt: Mapped[str] = mapped_column(Text)


class KnowledgeCitation(Scoped, Base):
    __tablename__ = "knowledge_citations"
    __table_args__ = (
        scoped("knowledge_chunks", "chunk_id", name="fk_citation_chunk"),
        scoped("requirement_analyses", "requirement_analysis_id", name="fk_citation_req_analysis"),
        scoped("test_case_revisions", "case_revision_id", name="fk_citation_case_revision"),
        scoped("failure_findings", "finding_id", name="fk_citation_finding"),
        UniqueConstraint("requirement_analysis_id", "chunk_id", name="uq_req_analysis_citation"),
        UniqueConstraint("case_revision_id", "chunk_id", name="uq_case_revision_citation"),
        UniqueConstraint("finding_id", "chunk_id", name="uq_finding_citation"),
        CheckConstraint(
            "num_nonnulls(requirement_analysis_id, case_revision_id, finding_id) = 1",
            name="ck_citation_target",
        ),
        Index("ix_citations_chunk", "chunk_id"),
    )

    chunk_id: Mapped[UUID]
    requirement_analysis_id: Mapped[UUID | None]
    case_revision_id: Mapped[UUID | None]
    finding_id: Mapped[UUID | None]


class AttemptLog(Scoped, Base):
    __tablename__ = "attempt_logs"
    __table_args__ = (scoped("attempts", "attempt_id", name="fk_app_log_attempt"),)

    attempt_id: Mapped[UUID]
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(160))
    request_ref: Mapped[str | None] = mapped_column(String(128))
    text: Mapped[str] = mapped_column(Text)


class FailureFinding(Scoped, Base):
    __tablename__ = "failure_findings"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_finding_scope"),
        UniqueConstraint("attempt_id", "version", name="uq_finding_version"),
        scoped("attempts", "attempt_id", name="fk_finding_attempt"),
        CheckConstraint("state IN ('queued','ready','failed')", name="ck_finding_state"),
    )

    attempt_id: Mapped[UUID]
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(12), default="queued")
    result: Mapped[dict | None] = mapped_column(JSON_VALUE)
    review: Mapped[dict | None] = mapped_column(JSON_VALUE)
    edit_version: Mapped[int] = mapped_column(default=1)
    error_code: Mapped[str | None] = mapped_column(String(64))


class RunReport(Scoped, Base):
    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("project_id", "id", name="uq_report_scope"),
        UniqueConstraint("run_id", "version", name="uq_report_version"),
        scoped("runs", "run_id", name="fk_report_run"),
        CheckConstraint("state IN ('queued','ready','failed')", name="ck_report_state"),
    )

    run_id: Mapped[UUID]
    version: Mapped[int]
    state: Mapped[str] = mapped_column(String(12), default="queued")
    snapshot: Mapped[dict | None] = mapped_column(JSON_VALUE)
    error_code: Mapped[str | None] = mapped_column(String(64))


class ReportExport(Scoped, Base):
    __tablename__ = "report_exports"
    __table_args__ = (
        scoped("reports", "report_id", name="fk_export_report"),
        UniqueConstraint("report_id", "format", name="uq_report_export_format"),
        CheckConstraint("format IN ('html','pdf')", name="ck_export_format"),
        CheckConstraint("state IN ('queued','ready','failed')", name="ck_export_state"),
    )

    report_id: Mapped[UUID]
    format: Mapped[str] = mapped_column(String(8))
    state: Mapped[str] = mapped_column(String(12), default="queued")
    storage_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    checksum: Mapped[str | None] = mapped_column(String(64))
    byte_size: Mapped[int | None]
    error_code: Mapped[str | None] = mapped_column(String(64))


class AnalysisJob(Scoped, Base):
    __tablename__ = "analysis_jobs"
    __table_args__ = (
        Index("ix_analysis_job_claim", "state", "lease_expires_at"),
        CheckConstraint(
            "kind IN ('index','finding','report','export','post_run')", name="ck_analysis_job_kind"
        ),
        CheckConstraint("state IN ('queued','running','finished')", name="ck_analysis_job_state"),
    )

    kind: Mapped[str] = mapped_column(String(16))
    resource_id: Mapped[UUID]
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    state: Mapped[str] = mapped_column(String(12), default="queued")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
