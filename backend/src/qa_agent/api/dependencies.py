import base64
import binascii
import hashlib
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from qa_agent.application.common import ProjectAccess, resolve_user
from qa_agent.domain.errors import Problem
from qa_agent.domain.identity import Identity
from qa_agent.integrations.browser_oidc import SESSION_COOKIE
from qa_agent.integrations.identity import invalid_token
from qa_agent.persistence.models import User

bearer = HTTPBearer(auto_error=False)


def session(request: Request):
    with request.app.state.sessions.begin() as transaction:
        yield transaction


Db = Annotated[Session, Depends(session, scope="function")]
IfMatch = Annotated[str | None, Header(alias="If-Match", max_length=128)]
IdempotencyKey = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9._-]{1,128}$")]


@dataclass(frozen=True)
class Actor:
    identity: Identity
    user: User


def authenticated(
    request: Request,
    db: Db,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    if credentials is None:
        controller = request.app.state.browser_oidc
        result = controller.read(db, request.cookies.get(SESSION_COOKIE))
        if result is None:
            raise invalid_token()
        user, browser_session = result
        controller.protect(request, browser_session)
        operator = user.subject in controller.settings.oidc_operator_subjects
        return Actor(Identity(user.issuer, user.subject, user.display_name, operator), user)
    if len(credentials.credentials) > 8192:
        raise invalid_token()
    identity = request.app.state.verifier.verify(credentials.credentials)
    return Actor(identity, resolve_user(db, identity))


Auth = Annotated[Actor, Depends(authenticated)]


def project_scope(project_id: UUID, request: Request, db: Db, actor: Auth):
    return ProjectAccess(db, project_id, actor.user.id, request.state.request_id)


Scope = Annotated[ProjectAccess, Depends(project_scope)]


@dataclass(frozen=True)
class Pagination:
    limit: int
    cursor: str | None
    context: str

    def apply(self, db: Session, query, column, render):
        if self.cursor:
            try:
                encoded = self.cursor.encode("ascii")
                decoded = base64.b64decode(encoded, altchars=b"-_", validate=True).decode()
                context, boundary = decoded.split(":", 1)
                if context != self.context:
                    raise ValueError("Cursor does not match filters")
                query = query.where(column > column.type.python_type(boundary))
            except (ValueError, UnicodeError, binascii.Error) as exc:
                raise Problem(
                    400, "invalid_cursor", "Use the next cursor from this collection."
                ) from exc
        rows = db.scalars(query.order_by(column).limit(self.limit + 1)).all()
        items = [render(row) for row in rows[: self.limit]]
        next_cursor = None
        if len(rows) > self.limit:
            boundary = getattr(rows[self.limit - 1], column.key)
            next_cursor = base64.urlsafe_b64encode(f"{self.context}:{boundary}".encode()).decode()
        return {"items": items, "next_cursor": next_cursor}


def pagination(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    cursor: Annotated[str | None, Query(max_length=256)] = None,
):
    filters = sorted(
        (key, value)
        for key, value in request.query_params.multi_items()
        if key not in {"limit", "cursor"}
    )
    context = hashlib.sha256(repr((request.url.path, filters)).encode()).hexdigest()
    return Pagination(limit, cursor, context)


Paging = Annotated[Pagination, Depends(pagination)]
