import hashlib
import json
from contextlib import asynccontextmanager, contextmanager
from typing import Annotated
from uuid import UUID, uuid4

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl, Field
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from qa_agent.api.dependencies import Pagination
from qa_agent.api.execution import ItemOut
from qa_agent.api.schemas import CaseOut, Page
from qa_agent.application.catalog import Catalog
from qa_agent.application.common import ProjectAccess, resolve_user
from qa_agent.application.execution import Execution
from qa_agent.application.jira import Jira
from qa_agent.config import Settings
from qa_agent.domain.catalog import CatalogKey, Model
from qa_agent.domain.errors import Problem
from qa_agent.domain.identity import Identity
from qa_agent.domain.jira import IssueKey, IssueSummary, JiraResult
from qa_agent.integrations.identity import OidcVerifier
from qa_agent.integrations.jira_cloud import JiraCloud
from qa_agent.persistence.database import create_sessions
from qa_agent.persistence.execution_models import Artifact, Run, RunItem
from qa_agent.persistence.models import Case

SCOPES = ["jira:read", "cases:read", "runs:read", "jira:write"]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
CREATE = ToolAnnotations(
    readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True
)
Cursor = Annotated[str | None, Field(max_length=256)]
Limit = Annotated[int, Field(ge=1, le=25)]


class EvidenceReference(Model):
    id: UUID
    kind: str
    content_url: str


class ObservedItem(ItemOut):
    artifacts: list[EvidenceReference]


class Results(Model):
    run_id: UUID
    state: str
    counts: dict[str, int]
    items: list[ObservedItem]
    next_cursor: str | None


class ResourceVerifier(TokenVerifier):
    def __init__(self, verifier, url):
        self.verifier = verifier
        self.url = url

    async def verify_token(self, token: str):
        if not token or len(token) > 8192:
            return None
        try:
            identity = await run_in_threadpool(self.verifier.verify, token)
        except Problem:
            return None
        return AccessToken(
            token=token,
            client_id=identity.client_id or identity.subject,
            subject=identity.subject,
            resource=self.url,
            scopes=sorted(identity.scopes),
            expires_at=identity.expires_at,
            claims={"issuer": identity.issuer, "name": identity.name},
        )


def pager(name, limit, cursor, *context):
    fingerprint = hashlib.sha256(json.dumps((name, *context), default=str).encode()).hexdigest()
    return Pagination(limit, cursor, fingerprint)


def build_server(settings, verifier, sessions, cloud):
    resource = settings.mcp_resource_url
    issuer = AnyHttpUrl(settings.oidc_issuer)
    sdk = MCPServer(
        "QA Automation",
        token_verifier=ResourceVerifier(verifier, str(resource)),
        auth=AuthSettings(
            issuer_url=issuer,
            resource_server_url=resource,
            scopes_supported=SCOPES,
            validate_token_resource=True,
        ),
    )

    @contextmanager
    def access(project_id, required):
        request_id = uuid4()
        try:
            token = get_access_token()
            if token is None or token.subject is None or required not in token.scopes:
                raise Problem(403, "scope_required", "The access token lacks this tool's scope.")
            identity = Identity(token.claims["issuer"], token.subject, token.claims["name"])
            with sessions.begin() as db:
                user = resolve_user(db, identity)
                scope = ProjectAccess(db, project_id, user.id, request_id)
                scope.require()
                yield scope
        except Problem as error:
            raise ToolError(
                json.dumps(
                    {
                        "code": error.code,
                        "request_id": str(request_id),
                        "message": error.detail,
                    }
                )
            ) from None

    @sdk.tool(annotations=READ_ONLY)
    def get_jira_issue(project_id: UUID, issue_key: IssueKey) -> IssueSummary:
        """Read a bounded Jira issue summary from the project's approved Jira destination."""
        with access(project_id, "jira:read") as scope:
            return Jira(scope, cloud).issue(issue_key)

    @sdk.tool(annotations=READ_ONLY)
    def read_test_cases(
        project_id: UUID,
        suite_id: UUID | None = None,
        case_key: CatalogKey | None = None,
        cursor: Cursor = None,
        limit: Limit = 25,
    ) -> Page[CaseOut]:
        """Read project-scoped test cases and their approved revision references."""
        with access(project_id, "cases:read") as scope:
            catalog = Catalog(scope)
            query = catalog.list_cases(suite_id=suite_id)
            if case_key:
                query = query.where(Case.key == case_key)
            page = pager("cases", limit, cursor, project_id, suite_id, case_key)
            return Page[CaseOut].model_validate(
                page.apply(scope.db, query, Case.id, catalog.case_summary)
            )

    @sdk.tool(annotations=READ_ONLY)
    def get_execution_results(
        project_id: UUID,
        run_id: UUID,
        cursor: Cursor = None,
        limit: Limit = 25,
    ) -> Results:
        """Read stored outcomes for a run. Use each attempt reference to inspect private evidence in the API."""
        with access(project_id, "runs:read") as scope:
            run = scope.get(Run, run_id)
            execution = Execution(scope)
            page = pager("results", limit, cursor, project_id, run_id)

            def item_out(item):
                data = execution.item_out(item)
                artifacts = []
                if data["attempt_id"] is not None:
                    artifacts = scope.db.scalars(
                        select(Artifact)
                        .where(
                            Artifact.project_id == project_id,
                            Artifact.attempt_id == data["attempt_id"],
                        )
                        .order_by(Artifact.kind)
                    ).all()
                return {
                    **data,
                    "artifacts": [
                        {
                            "id": artifact.id,
                            "kind": artifact.kind,
                            "content_url": execution.artifact_out(artifact)["content_url"],
                        }
                        for artifact in artifacts
                    ],
                }

            items = page.apply(scope.db, execution.items(run.id), RunItem.id, item_out)
            return Results(
                run_id=run.id, state=run.state, counts=execution.summary(run)["counts"], **items
            )

    @sdk.tool(annotations=CREATE)
    def create_approved_jira_bug(project_id: UUID, draft_revision_id: UUID) -> JiraResult:
        """Queue one Jira bug from an unexpired human-approved draft revision. Replays return its status."""
        with access(project_id, "jira:write") as scope:
            jira = Jira(scope)
            return jira.result(jira.submit(draft_revision_id))

    return sdk


def create_app(settings: Settings | None = None, verifier=None, cloud=None):
    settings = settings or Settings()
    resource = settings.mcp_resource_url
    if (
        resource is None
        or resource.path != "/mcp"
        or resource.username
        or resource.password
        or resource.query
        or resource.fragment
        or str(resource) == settings.oidc_audience
        or (resource.scheme != "https" and resource.host not in {"127.0.0.1", "localhost", "[::1]"})
    ):
        raise ValueError(
            "Set QA_MCP_RESOURCE_URL to a dedicated HTTPS /mcp resource or a loopback /mcp URL."
        )
    verifier = verifier or OidcVerifier(
        settings.model_copy(update={"oidc_audience": str(resource)}),
        strict_audience=True,
    )
    cloud = cloud or JiraCloud(settings.jira_sites)
    sessions = create_sessions(settings.database_url.get_secret_value())
    sdk = build_server(settings, verifier, sessions, cloud)
    host = resource.host
    authority = f"{host}:{resource.port}"
    origins = [f"{resource.scheme}://{authority}"]
    app = sdk.streamable_http_app(
        json_response=True,
        stateless_http=True,
        max_request_body_size=65536,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[host, authority],
            allowed_origins=origins,
        ),
    )
    lifespan = app.router.lifespan_context

    @contextmanager
    def resources():
        try:
            yield
        finally:
            sessions.kw["bind"].dispose()
            cloud.close()

    # Keep the SDK's Streamable HTTP lifespan active before releasing local clients.
    @asynccontextmanager
    async def serve(application):
        with resources():
            async with lifespan(application) as state:
                yield state

    app.router.lifespan_context = serve
    return app
