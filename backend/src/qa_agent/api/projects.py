from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from qa_agent.api.dependencies import Auth, Db, IfMatch, Paging, Scope
from qa_agent.api.schemas import (
    GroupCreate,
    GroupOut,
    GroupPatch,
    IdentityOut,
    MemberIn,
    MemberOut,
    Page,
    ProjectCreate,
    ProjectOut,
)
from qa_agent.application.catalog import Catalog
from qa_agent.application.common import ProjectAccess, etag
from qa_agent.domain.catalog import Role
from qa_agent.domain.errors import conflict, denied, missing
from qa_agent.persistence.models import Feature, Member, Project, Suite, User

router = APIRouter()
project = APIRouter(prefix="/projects/{project_id}")
ADMIN = frozenset({Role.ADMIN})


@router.get("/me", response_model=IdentityOut)
def read_identity(actor: Auth):
    return {
        "id": actor.user.id,
        "display_name": actor.user.display_name,
        "is_instance_operator": actor.identity.operator,
    }


@router.get("/projects", response_model=Page[ProjectOut])
def list_projects(db: Db, actor: Auth, page: Paging):
    membership = select(Member).where(Member.user_id == actor.user.id).subquery()
    query = (
        select(Project)
        .join(membership, membership.c.project_id == Project.id)
        .where(
            Project.archived_at.is_(None),
        )
    )

    def render(item):
        role = db.scalar(
            select(Member.role).where(
                Member.project_id == item.id,
                Member.user_id == actor.user.id,
            )
        )
        return ProjectOut(id=item.id, slug=item.slug, name=item.name, role=role)

    return page.apply(db, query, Project.id, render)


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(data: ProjectCreate, request: Request, response: Response, db: Db, actor: Auth):
    if not actor.identity.operator:
        raise denied()
    admin_id = data.initial_admin_user_id or actor.user.id
    admin = db.get(User, admin_id)
    if admin is None or admin.disabled_at is not None:
        raise missing()
    item = Project(slug=data.slug, name=data.name)
    try:
        with db.begin_nested():
            db.add(item)
            db.flush()
    except IntegrityError as exc:
        raise conflict("duplicate_project_slug", "The project slug is already in use.") from exc
    db.add(Member(project_id=item.id, user_id=admin_id, role=Role.ADMIN))
    scope = ProjectAccess(db, item.id, actor.user.id, request.state.request_id)
    scope.audit("project.created", item.id, initial_admin_id=str(admin_id))
    response.headers["Location"] = f"/api/v1/projects/{item.id}"
    return ProjectOut(
        id=item.id,
        slug=item.slug,
        name=item.name,
        role=Role.ADMIN if admin_id == actor.user.id else None,
    )


@project.get("", response_model=ProjectOut)
def read_project(scope: Scope):
    role = scope.require()
    item = scope.db.get(Project, scope.project_id)
    return ProjectOut(id=item.id, slug=item.slug, name=item.name, role=role)


def member_out(scope, member):
    user = scope.db.get(User, member.user_id)
    return MemberOut(user_id=member.user_id, role=member.role, display_name=user.display_name)


def membership(scope, user_id):
    return scope.db.scalar(
        select(Member).where(
            Member.project_id == scope.project_id,
            Member.user_id == user_id,
        )
    )


def protect_last_admin(scope, member):
    if member.role == Role.ADMIN:
        count = scope.db.scalar(
            select(func.count())
            .select_from(Member)
            .join(
                User,
                User.id == Member.user_id,
            )
            .where(
                Member.project_id == scope.project_id,
                Member.role == Role.ADMIN,
                User.disabled_at.is_(None),
            )
        )
        user = scope.db.get(User, member.user_id)
        if count <= 1 and user.disabled_at is None:
            raise conflict("last_project_admin", "Assign another administrator before this change.")


@project.get("/members", response_model=Page[MemberOut])
def list_members(scope: Scope, page: Paging):
    scope.require(ADMIN)
    query = select(Member).where(Member.project_id == scope.project_id)
    return page.apply(scope.db, query, Member.id, lambda member: member_out(scope, member))


@project.get("/members/{user_id}", response_model=MemberOut)
def read_member(user_id: UUID, scope: Scope):
    scope.require(ADMIN)
    member = membership(scope, user_id)
    if member is None:
        raise missing()
    return member_out(scope, member)


@project.put(
    "/members/{user_id}",
    response_model=MemberOut,
    responses={201: {"model": MemberOut, "description": "Membership assigned"}},
)
def put_member(user_id: UUID, data: MemberIn, scope: Scope, response: Response):
    scope.require(ADMIN, write=True)
    user = scope.db.get(User, user_id)
    if user is None or user.disabled_at is not None:
        raise missing()
    member = membership(scope, user_id)
    if member is None:
        member = Member(project_id=scope.project_id, user_id=user_id, role=data.role)
        scope.db.add(member)
        response.status_code = 201
        response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/members/{user_id}"
        scope.audit("membership.assigned", user_id, role=data.role)
    elif member.role != data.role:
        protect_last_admin(scope, member)
        member.role = data.role
        scope.audit("membership.changed", user_id, role=data.role)
    return member_out(scope, member)


@project.delete("/members/{user_id}", status_code=204)
def delete_member(user_id: UUID, scope: Scope):
    scope.require(ADMIN, write=True)
    member = membership(scope, user_id)
    if member is None:
        raise missing()
    protect_last_admin(scope, member)
    scope.db.delete(member)
    scope.audit("membership.removed", user_id)


def group_out(item):
    return GroupOut(id=item.id, key=item.key, name=item.name, archived=item.archived_at is not None)


def group_routes(prefix, model):
    groups = APIRouter(prefix=f"/{prefix}", tags=[prefix])

    @groups.get("", response_model=Page[GroupOut], name=f"list_{prefix}")
    def list_groups(scope: Scope, page: Paging, archived: bool = False):
        scope.require()
        query = select(model).where(model.project_id == scope.project_id)
        query = query.where(
            model.archived_at.is_not(None) if archived else model.archived_at.is_(None)
        )
        return page.apply(scope.db, query, model.id, group_out)

    @groups.post("", response_model=GroupOut, status_code=201, name=f"create_{prefix}")
    def create_group(data: GroupCreate, scope: Scope, response: Response):
        item = Catalog(scope).create_group(model, data.key, data.name)
        response.headers["Location"] = f"/api/v1/projects/{scope.project_id}/{prefix}/{item.id}"
        response.headers["ETag"] = etag(item)
        return group_out(item)

    @groups.get("/{resource_id}", response_model=GroupOut, name=f"read_{prefix}")
    def read_group(resource_id: UUID, scope: Scope, response: Response):
        scope.require()
        item = scope.get(model, resource_id)
        response.headers["ETag"] = etag(item)
        return group_out(item)

    @groups.patch("/{resource_id}", response_model=GroupOut, name=f"update_{prefix}")
    def patch_group(
        resource_id: UUID,
        data: GroupPatch,
        scope: Scope,
        response: Response,
        if_match: IfMatch = None,
    ):
        item = Catalog(scope).edit_group(model, resource_id, data, if_match)
        response.headers["ETag"] = etag(item)
        return group_out(item)

    return groups


project.include_router(group_routes("features", Feature))
project.include_router(group_routes("suites", Suite))
router.include_router(project)
