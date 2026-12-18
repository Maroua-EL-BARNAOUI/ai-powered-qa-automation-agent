import hashlib
import json
import re
from uuid import UUID, uuid5

from sqlalchemy import func, select

from qa_agent.application.common import ProjectAccess
from qa_agent.domain.catalog import ReviewState, Role
from qa_agent.domain.errors import conflict, missing
from qa_agent.persistence.knowledge_models import (
    AnalysisJob,
    KnowledgeChunk,
    KnowledgeCitation,
    KnowledgeRevision,
    KnowledgeSource,
    RunReport,
)
from qa_agent.persistence.models import Review, Revision, TestStep, now
from qa_agent.persistence.requirement_models import Criterion, RequirementRevision

ADMIN = frozenset({Role.ADMIN})
SENSITIVE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----|"
    r"\b(?:sk-(?:proj-)?|gh[pousr]_|github_pat_)[\w-]{20,}|"
    r"\bBearer\s+[\w.+/=-]{10,}|\b(?:password|api[_-]?key)\s*[:=]\s*\S+",
    re.IGNORECASE | re.DOTALL,
)


def redact(text: str) -> str:
    return SENSITIVE.sub("[redacted]", text.replace("\x00", ""))


def sections(content):
    heading = "Document"
    words = []
    for line in content.splitlines():
        if match := re.match(r"^#{1,6}\s+(.+)$", line):
            if words:
                yield heading, "\n".join(words).strip()
                words = []
            heading = match.group(1)[:160]
        else:
            words.append(line)
    if words:
        yield heading, "\n".join(words).strip()


def chunk_text(content):
    for title, block in sections(content):
        for start in range(0, len(block), 1100):
            excerpt = block[max(0, start - 80) : start + 1100].strip()
            if excerpt:
                yield title, excerpt


def enqueue(scope, kind, resource_id):
    scope.db.add(
        AnalysisJob(
            project_id=scope.project_id,
            actor_id=scope.user_id,
            kind=kind,
            resource_id=resource_id,
        )
    )


class Knowledge:
    def __init__(self, scope: ProjectAccess):
        self.scope = scope
        self.db = scope.db
        self.pid = scope.project_id

    def _source_text(self, kind, data):
        if kind == "document":
            if data.content is None:
                raise conflict(
                    "document_text_required", "Supply plain text or Markdown for a document."
                )
            return redact(data.content.strip())
        if data.reference_id is None:
            raise conflict("source_reference_required", "Select an existing resource revision.")
        if kind == "requirement":
            revision = self.scope.get(RequirementRevision, data.reference_id)
            criteria = self.db.scalars(
                select(Criterion)
                .where(
                    Criterion.project_id == self.pid,
                    Criterion.requirement_revision_id == revision.id,
                )
                .order_by(Criterion.key)
            ).all()
            text = "\n".join(
                [f"# {revision.title}", revision.text, *(item.description for item in criteria)]
            )
        elif kind == "test_case":
            revision = self.scope.get(Revision, data.reference_id)
            approved = self.db.scalar(
                select(Review.id).where(
                    Review.case_revision_id == revision.id,
                    Review.state == ReviewState.APPROVED,
                )
            )
            if approved is None:
                raise conflict("case_revision_not_approved", "Index an approved case revision.")
            steps = self.db.scalars(
                select(TestStep)
                .where(
                    TestStep.project_id == self.pid,
                    TestStep.case_revision_id == revision.id,
                )
                .order_by(TestStep.position)
            ).all()
            text = "\n".join(
                [
                    revision.description,
                    revision.preconditions,
                    *(step.instruction for step in steps),
                    revision.expected_result,
                ]
            )
        else:
            report = self.scope.get(RunReport, data.reference_id)
            if report.state != "ready":
                raise conflict("report_unavailable", "Select a completed report.")
            text = json.dumps(report.snapshot, ensure_ascii=False, indent=2)
        return redact(text[:64000])

    def save(self, data, source_id=None):
        self.scope.require(ADMIN, write=True)
        if source_id is None:
            source = KnowledgeSource(project_id=self.pid, title=data.title, kind=data.kind)
            self.db.add(source)
            self.db.flush()
            version = 1
        else:
            source = self.scope.get(KnowledgeSource, source_id)
            if source.retired_at is not None:
                raise conflict(
                    "source_retired", "Create a new source instead of revising a retired source."
                )
            version = (
                self.db.scalar(
                    select(func.max(KnowledgeRevision.version)).where(
                        KnowledgeRevision.project_id == self.pid,
                        KnowledgeRevision.source_id == source.id,
                    )
                )
                + 1
            )
        text = self._source_text(source.kind, data)
        revision = KnowledgeRevision(
            project_id=self.pid,
            source_id=source.id,
            version=version,
            content=text,
            content_hash=hashlib.sha256(text.encode()).hexdigest(),
            reference_id=data.reference_id,
        )
        self.db.add(revision)
        self.db.flush()
        enqueue(self.scope, "index", revision.id)
        self.scope.audit("knowledge.index_requested", source.id, revision_id=str(revision.id))
        return source

    def retire(self, source_id):
        self.scope.require(ADMIN, write=True)
        source = self.scope.get(KnowledgeSource, source_id)
        if source.retired_at is None:
            source.retired_at = now()
            self.scope.audit("knowledge.retired", source.id)
        return source

    def source_out(self, source):
        revisions = self.db.scalars(
            select(KnowledgeRevision)
            .where(
                KnowledgeRevision.project_id == self.pid,
                KnowledgeRevision.source_id == source.id,
            )
            .order_by(KnowledgeRevision.version.desc())
        ).all()
        return {
            "id": source.id,
            "title": source.title,
            "kind": source.kind,
            "active_version": source.active_version,
            "retired": source.retired_at is not None,
            "revisions": [
                {
                    "id": rev.id,
                    "version": rev.version,
                    "state": rev.state,
                    "reference_id": rev.reference_id,
                    "error_code": rev.error_code,
                }
                for rev in revisions
            ],
        }

    def index(self, revision, index):
        source = self.scope.get(KnowledgeSource, revision.source_id)
        if source.retired_at is not None:
            raise conflict("source_retired", "This source was retired before indexing.")
        chunks = [
            KnowledgeChunk(
                id=uuid5(revision.id, str(position)),
                project_id=self.pid,
                revision_id=revision.id,
                position=position,
                anchor=anchor,
                excerpt=excerpt,
            )
            for position, (anchor, excerpt) in enumerate(chunk_text(revision.content), 1)
        ]
        if not chunks:
            raise conflict("empty_knowledge_revision", "No text was found in this source.")
        index.put(self.pid, revision.id, chunks)
        self.db.add_all(chunks)
        revision.state = "ready"
        if source.active_version is None or source.active_version < revision.version:
            source.active_version = revision.version

    def _active(self):
        return (
            select(KnowledgeRevision)
            .join(
                KnowledgeSource,
                KnowledgeSource.id == KnowledgeRevision.source_id,
            )
            .where(
                KnowledgeRevision.project_id == self.pid,
                KnowledgeSource.project_id == self.pid,
                KnowledgeSource.retired_at.is_(None),
                KnowledgeRevision.state == "ready",
                KnowledgeRevision.version == KnowledgeSource.active_version,
            )
        )

    def find(self, text, index, *, limit=5):
        self.scope.require()
        if index is None:
            return []
        active = self._active().with_only_columns(KnowledgeRevision.id)
        ids = index.candidates(self.pid, redact(text)[:12000], self.db.scalars(active).all())
        if not ids:
            return []
        eligible = self.db.scalars(
            select(KnowledgeChunk).where(
                KnowledgeChunk.project_id == self.pid,
                KnowledgeChunk.id.in_(ids),
                KnowledgeChunk.revision_id.in_(active),
            )
        ).all()
        found = {item.id: item for item in eligible}
        return [self.citation(found[chunk_id]) for chunk_id in ids if chunk_id in found][:limit]

    def citation(self, chunk):
        revision = self.scope.get(KnowledgeRevision, chunk.revision_id)
        source = self.scope.get(KnowledgeSource, revision.source_id)
        return {
            "id": str(chunk.id),
            "source_id": str(source.id),
            "revision_id": str(revision.id),
            "source_title": source.title,
            "version": revision.version,
            "anchor": chunk.anchor,
            "excerpt": chunk.excerpt,
        }

    def cite(self, ids, **parent):
        unique = list(dict.fromkeys(UUID(value) for value in ids))
        if not unique:
            return
        active = self._active().with_only_columns(KnowledgeRevision.id)
        available = self.db.scalars(
            select(KnowledgeChunk.id).where(
                KnowledgeChunk.project_id == self.pid,
                KnowledgeChunk.id.in_(unique),
                KnowledgeChunk.revision_id.in_(active),
            )
        ).all()
        if set(available) != set(unique):
            raise missing()
        self.db.add_all(
            [KnowledgeCitation(project_id=self.pid, chunk_id=item, **parent) for item in unique]
        )

    def citations(self, **parent):
        column_name, parent_id = next(iter(parent.items()))
        ids = self.db.scalars(
            select(KnowledgeCitation.chunk_id)
            .where(
                KnowledgeCitation.project_id == self.pid,
                getattr(KnowledgeCitation, column_name) == parent_id,
            )
            .order_by(KnowledgeCitation.chunk_id)
        ).all()
        return [self.citation(self.scope.get(KnowledgeChunk, chunk_id)) for chunk_id in ids]
