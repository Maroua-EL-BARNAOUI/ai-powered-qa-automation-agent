from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from qa_agent.api.dependencies import Db
from qa_agent.domain.errors import Problem
from qa_agent.integrations.browser_oidc import FLOW_COOKIE, FLOW_TTL, SESSION_COOKIE

router = APIRouter(prefix="/session", tags=["Browser session"])


@router.get("")
def session_info(request: Request, response: Response, db: Db):
    controller = request.app.state.browser_oidc
    response.headers["Cache-Control"] = "no-store"
    result = controller.read(db, request.cookies.get(SESSION_COOKIE))
    if result is None:
        return {"authenticated": False, "login_enabled": controller.enabled}
    user, session = result
    return {
        "authenticated": True,
        "login_enabled": True,
        "csrf_token": session.csrf_token,
        "expires_at": session.expires_at,
        "user": {
            "id": user.id,
            "display_name": user.display_name,
            "is_instance_operator": user.subject in controller.settings.oidc_operator_subjects,
        },
    }


@router.get("/login")
def start_login(request: Request):
    controller = request.app.state.browser_oidc
    url, state = controller.start()
    response = RedirectResponse(
        url,
        status_code=303,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    response.set_cookie(
        FLOW_COOKIE,
        state,
        max_age=int(FLOW_TTL.total_seconds()),
        path="/api/v1/session",
        secure=controller.secure,
        httponly=True,
        samesite="lax",
    )
    return response


@router.get("/callback")
def callback(
    request: Request,
    code: Annotated[str | None, Query(max_length=4096)] = None,
    state: Annotated[str | None, Query(max_length=100)] = None,
):
    controller = request.app.state.browser_oidc
    if not controller.enabled:
        raise Problem(503, "web_login_unconfigured", "Configure browser sign-in.")
    try:
        session, ttl = controller.finish(
            code=code,
            state=state,
            cookie=request.cookies.get(FLOW_COOKIE),
            previous_cookie=request.cookies.get(SESSION_COOKIE),
        )
    except Problem:
        response = RedirectResponse(
            controller.origin + "/?login=retry",
            status_code=303,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
    else:
        response = RedirectResponse(
            controller.origin + "/",
            status_code=303,
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )
        response.set_cookie(
            SESSION_COOKIE,
            session,
            max_age=ttl,
            path="/",
            httponly=True,
            secure=controller.secure,
            samesite="lax",
        )
    response.delete_cookie(
        FLOW_COOKIE, path="/api/v1/session", secure=controller.secure, httponly=True
    )
    return response


@router.post("/logout", status_code=204)
def logout(request: Request, db: Db):
    controller = request.app.state.browser_oidc
    controller.end(db, request)
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=controller.secure, httponly=True)
    return response
