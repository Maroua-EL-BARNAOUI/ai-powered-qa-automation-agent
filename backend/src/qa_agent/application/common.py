from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from qa_agent.domain.catalog import Role
from qa_agent.domain.errors import Problem, denied, missing
from qa_agent.domain.identity import Identity
from qa_agent.persistence.models import AuditEvent, Member, Project, User


def resolve_user(db: Session, identity: Identity) -> User:
    query = select(User).where(User.issuer == identity.issuer, User.subject == identity.subject)
    user = db.scalar(query)
    if user is None:
        try:
            with db.begin_nested():
                user = User(
                    issuer=identity.issuer,
                    subject=identity.subject,
                    display_name=identity.name,
                )
                db.add(user)
                db.flush()
        except IntegrityError:
            user = db.scalar(query)
            if user is None:
                raise
    if user.disabled_at is not None:
        raise denied()
    return user


class ProjectAccess:
    def __init__(self, db: Session, project_id: UUID, user_id: UUID, request_id: UUID):
        self.db = db
        self.project_id = project_id
        self.user_id = user_id
        self.request_id = request_id

    def require(self, roles: frozenset[Role] | None = None, *, write: bool = False) -> Role:
        project = select(Project).where(
            Project.id == self.project_id,
            Project.archived_at.is_(None),
        )
        # Serialize mutations within a project. Membership checks happen after this lock.
        if write:
            project = project.with_for_update()
        if self.db.scalar(project) is None:
            raise missing()
        role = self.db.scalar(
            select(Member.role).where(
                Member.project_id == self.project_id,
                Member.user_id == self.user_id,
            )
        )
        if role is None:
            raise missing()
        if roles is not None and role not in roles:
            raise denied()
        return Role(role)

    def get(self, model, resource_id):
        resource = self.db.scalar(
            select(model).where(model.project_id == self.project_id, model.id == resource_id)
        )
        if resource is None:
            raise missing()
        return resource

    def audit(self, action: str, resource_id: UUID, **details):
        self.db.add(
            AuditEvent(
                project_id=self.project_id,
                actor_id=self.user_id,
                resource_id=resource_id,
                request_id=self.request_id,
                action=action,
                details=details,
            )
        )


def etag(record) -> str:
    return f'"{record.id}:{record.edit_version}"'


def require_version(record, supplied: str | None) -> None:
    if supplied is None:
        raise Problem(428, "version_required", "Read the resource and send its ETag in If-Match.")
    if supplied != etag(record):
        raise Problem(412, "stale_version", "The resource changed. Read its latest version.")
