import json
import logging
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from starlette.exceptions import HTTPException

from qa_agent.api import (
    browser_sessions,
    cases,
    dashboard,
    execution,
    imports,
    jira,
    knowledge,
    projects,
    requirements,
)
from qa_agent.api.schemas import ProblemOut
from qa_agent.application.imports import MAX_BYTES
from qa_agent.config import Settings
from qa_agent.domain.errors import Problem
from qa_agent.integrations.browser_oidc import BrowserOidc
from qa_agent.integrations.identity import OidcVerifier, TokenVerifier
from qa_agent.integrations.jira_cloud import JiraCloud
from qa_agent.persistence.database import create_sessions
from qa_agent.persistence.models import Project

log = logging.getLogger("uvicorn.error.qa_agent")


def send_problem(request: Request, problem: Problem):
    body = {
        "type": f"urn:qa-agent:problem:{problem.code}",
        "title": problem.code.replace("_", " ").capitalize(),
        "status": problem.status,
        "detail": problem.detail,
        "instance": request.url.path,
        "code": problem.code,
        "request_id": str(request.state.request_id),
    }
    if problem.errors:
        body["errors"] = problem.errors
    headers = {"WWW-Authenticate": "Bearer"} if problem.status == 401 else {}
    return JSONResponse(
        body, status_code=problem.status, media_type="application/problem+json", headers=headers
    )


class RequestBodyLimit:
    """Limit multipart and JSON bodies before the framework parses them."""

    def __init__(self, app, limit: int):
        self.app = app
        self.limit = limit

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in {"POST", "PUT", "PATCH"}:
            await self.app(scope, receive, send)
            return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > self.limit:
                response = send_problem(
                    Request(scope),
                    Problem(
                        413,
                        "upload_too_large",
                        "The request body exceeds the API limit.",
                    ),
                )
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        messages = iter([{"type": "http.request", "body": bytes(body), "more_body": False}])
        del body

        async def replay():
            message = next(messages, None)
            return message if message is not None else await receive()

        await self.app(scope, replay, send)


def create_app(
    settings: Settings | None = None, verifier: TokenVerifier | None = None, jira_cloud=None
):
    settings = settings or Settings()
    sessions = create_sessions(settings.database_url.get_secret_value())
    jira_cloud = jira_cloud or JiraCloud(settings.jira_sites)
    verifier = verifier or OidcVerifier(settings)
    browser_oidc = BrowserOidc(settings, sessions, verifier)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            yield
        finally:
            sessions.kw["bind"].dispose()
            jira_cloud.close()
            browser_oidc.http.close()

    app = FastAPI(title="AI-Powered QA Automation Agent API", version="0.1.0", lifespan=lifespan)
    app.state.sessions = sessions
    app.state.verifier = verifier
    app.state.browser_oidc = browser_oidc
    app.state.settings = settings
    app.state.jira_cloud = jira_cloud
    app.add_middleware(RequestBodyLimit, limit=MAX_BYTES + 1024 * 1024)

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request.state.request_id = uuid4()
        start = perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = str(request.state.request_id)
            return response
        finally:
            route = request.scope.get("route")
            log.info(
                json.dumps(
                    {
                        "event": "http_request",
                        "request_id": str(request.state.request_id),
                        "timestamp": datetime.now(UTC).isoformat(),
                        "method": request.method,
                        "route": getattr(route, "path", "unmatched"),
                        "status": status,
                        "duration_ms": round((perf_counter() - start) * 1000, 2),
                    }
                )
            )

    @app.exception_handler(Problem)
    async def domain_problem(request: Request, error: Problem):
        return send_problem(request, error)

    @app.exception_handler(RequestValidationError)
    async def validation_problem(request: Request, error: RequestValidationError):
        fields = [{"path": list(item["loc"]), "code": item["type"]} for item in error.errors()]
        return send_problem(
            request,
            Problem(
                422,
                "validation_failed",
                "One or more request fields are invalid.",
                fields,
            ),
        )

    @app.exception_handler(HTTPException)
    async def http_problem(request: Request, error: HTTPException):
        code = {
            400: "invalid_request",
            404: "resource_not_found",
            405: "method_not_allowed",
        }.get(error.status_code, "http_error")
        response = send_problem(
            request, Problem(error.status_code, code, "The request could not be served.")
        )
        if error.headers:
            response.headers.update(error.headers)
        return response

    @app.exception_handler(OperationalError)
    async def storage_problem(request: Request, _error: OperationalError):
        return send_problem(
            request, Problem(503, "dependency_unavailable", "The database is unavailable.")
        )

    @app.exception_handler(Exception)
    async def unexpected_problem(request: Request, _error: Exception):
        # Log correlation without exception strings that might carry private input.
        log.error(
            json.dumps({"event": "internal_error", "request_id": str(request.state.request_id)})
        )
        response = send_problem(
            request, Problem(500, "internal_error", "An unexpected error occurred.")
        )
        response.headers["X-Request-ID"] = str(request.state.request_id)
        return response

    @app.get("/health/live", tags=["Health"])
    def live():
        return {"status": "ok"}

    @app.get("/health/ready", tags=["Health"])
    def ready():
        try:
            with sessions() as db:
                db.execute(select(Project.id).limit(1))
        except (OperationalError, ProgrammingError):
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    for router in (
        projects.router,
        cases.router,
        imports.router,
        execution.router,
        requirements.router,
        knowledge.router,
        jira.router,
        browser_sessions.router,
        dashboard.router,
    ):
        app.include_router(router, prefix="/api/v1")

    def openapi():
        if app.openapi_schema is None:
            schema = get_openapi(title=app.title, version=app.version, routes=app.routes)
            problem = ProblemOut.model_json_schema()
            schema.setdefault("components", {}).setdefault("schemas", {})["ProblemOut"] = problem
            for path, path_item in schema["paths"].items():
                if not path.startswith("/api/v1/"):
                    continue
                for operation in path_item.values():
                    descriptions = {"401": "Authentication required", "403": "Permission denied"}
                    if "422" in operation["responses"]:
                        descriptions["422"] = "Request validation failed"
                    for code, description in descriptions.items():
                        operation["responses"][code] = {
                            "description": description,
                            "content": {
                                "application/problem+json": {
                                    "schema": {"$ref": "#/components/schemas/ProblemOut"},
                                }
                            },
                        }
            app.openapi_schema = schema
        return app.openapi_schema

    app.openapi = openapi
    return app
