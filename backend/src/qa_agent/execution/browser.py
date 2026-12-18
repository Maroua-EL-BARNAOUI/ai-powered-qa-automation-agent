import json
import re
import sys
from pathlib import Path
from time import perf_counter
from typing import Literal
from urllib.parse import urlsplit

from playwright.sync_api import Error, Route, TimeoutError, expect, sync_playwright
from pydantic import Field, StringConstraints
from typing_extensions import Annotated

from qa_agent.domain.browser import (
    AssertText,
    AssertValue,
    BindingSpec,
    Click,
    Fill,
    OpenRoute,
    TestIdLocator,
)
from qa_agent.domain.catalog import Model

ROUTES = {"cart": "/cart"}
FIXTURES = {"minimum_quantity": "1", "maximum_quantity": "5", "above_maximum": "6"}
STEP_TIMEOUT_MS = 2000
Origin = Annotated[str, StringConstraints(pattern=r"^http://127\.0\.0\.1:[0-9]{4,5}$")]


class BrowserJob(Model):
    origin: Origin
    spec: BindingSpec


class ObservedStep(Model):
    position: int
    action: str
    status: Literal["passed", "failed", "errored"]
    duration_ms: int = Field(ge=0)
    detail: str | None = None


class BrowserResult(Model):
    status: Literal["passed", "failed", "errored", "incomplete"]
    duration_ms: int = Field(ge=0)
    error_code: str | None = None
    detail: str | None = None
    steps: list[ObservedStep] = Field(default_factory=list, max_length=20)
    capture_errors: list[str] = Field(default_factory=list, max_length=16)


def elapsed(start: float) -> int:
    return round((perf_counter() - start) * 1000)


def safe_text(value: str, limit: int = 1200) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", value)[:limit]


def route_request(route: Route, expected_origin: str) -> None:
    destination = urlsplit(route.request.url)
    origin = f"{destination.scheme}://{destination.netloc}"
    if (
        origin != expected_origin
        or destination.path not in {"/cart", "/favicon.ico"}
        or destination.query
        or route.request.method != "GET"
    ):
        route.abort("blockedbyclient")
        return
    try:
        # Intercept the first response. The browser must never follow a redirect outside the demo.
        response = route.fetch(max_redirects=0, max_retries=0, timeout=STEP_TIMEOUT_MS)
        try:
            if 300 <= response.status < 400:
                route.abort("blockedbyclient")
            else:
                route.fulfill(response=response)
        finally:
            response.dispose()
    except Error:
        route.abort("failed")


def perform(page, origin, step):
    if isinstance(step, OpenRoute):
        response = page.goto(f"{origin}{ROUTES[step.route]}", wait_until="domcontentloaded")
        if response is None or not response.ok:
            raise Error("The demonstration page did not return a successful response.")
        return
    reference = step.locator
    if isinstance(reference, TestIdLocator):
        locator = page.get_by_test_id(reference.value)
    else:
        locator = page.get_by_role(reference.role, name=reference.name, exact=True)
    if isinstance(step, Fill):
        locator.fill(FIXTURES[step.fixture] if step.fixture else step.value)
    elif isinstance(step, Click):
        locator.click()
    elif isinstance(step, AssertValue):
        expect(locator).to_have_value(step.expected, timeout=STEP_TIMEOUT_MS)
    elif isinstance(step, AssertText):
        expect(locator).to_have_text(step.expected, timeout=STEP_TIMEOUT_MS)


def evaluate(page, job: BrowserJob, started: float) -> BrowserResult:
    result = BrowserResult(status="passed", duration_ms=0)
    for index, definition in enumerate(job.spec.steps, 1):
        step_time = perf_counter()
        step = ObservedStep(
            position=index, action=definition.action, status="passed", duration_ms=0
        )
        try:
            perform(page, job.origin, definition)
        except AssertionError as exc:
            step.status, step.detail = "failed", safe_text(str(exc))
            result.status, result.error_code = "failed", "assertion_mismatch"
        except TimeoutError as exc:
            step.status, step.detail = "errored", safe_text(str(exc))
            result.status, result.error_code = "errored", "action_timeout"
        except Error as exc:
            step.status, step.detail = "errored", safe_text(str(exc))
            result.status = "errored"
            result.error_code = (
                "navigation_error" if isinstance(definition, OpenRoute) else "browser_action_error"
            )
        step.duration_ms = elapsed(step_time)
        result.steps.append(step)
        if step.detail is not None:
            result.detail = step.detail
            break
    result.duration_ms = elapsed(started)
    return result


def execute(job: BrowserJob, directory: Path) -> BrowserResult:
    started = perf_counter()
    events = []
    result = BrowserResult(status="errored", duration_ms=0, error_code="browser_start_failed")

    def record(event, message):
        if len(events) < 100:
            events.append(
                {"elapsed_ms": elapsed(started), "event": event, "message": safe_text(message, 500)}
            )

    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                chromium_sandbox=True,
                timeout=12_000,
            )
            try:
                context = browser.new_context(accept_downloads=False, service_workers="block")
                try:
                    context.route("**/*", lambda route: route_request(route, job.origin))
                    context.route_web_socket("**/*", lambda socket: socket.close(code=1008))
                    context.set_default_timeout(STEP_TIMEOUT_MS)
                    context.tracing.start(screenshots=True, snapshots=True)
                    page = context.new_page()
                    page.on("console", lambda message: record(message.type, message.text))
                    page.on("pageerror", lambda error: record("page_error", str(error)))
                    page.on(
                        "requestfailed",
                        lambda request: record(
                            "request_failed", request.failure or "Request failed"
                        ),
                    )
                    result = evaluate(page, job, started)
                    try:
                        page.screenshot(path=directory / "screenshot.png", timeout=STEP_TIMEOUT_MS)
                    except Error:
                        result.capture_errors.append("screenshot_unavailable")
                    try:
                        if result.status == "passed":
                            context.tracing.stop()
                        else:
                            context.tracing.stop(path=directory / "trace.zip")
                    except Error:
                        result.capture_errors.append("trace_unavailable")
                finally:
                    context.close()
            finally:
                browser.close()
    except Error:
        if result.error_code == "browser_start_failed":
            result.detail = "Chromium or its isolated browser context could not be initialized."
        else:
            result.capture_errors.append("browser_cleanup_incomplete")
    try:
        (directory / "console.json").write_text(json.dumps(events), encoding="utf-8")
    except OSError:
        result.capture_errors.append("log_unavailable")
    result.duration_ms = elapsed(started)
    return result


def main() -> None:
    job = BrowserJob.model_validate_json(sys.stdin.buffer.read(32_001))
    response = execute(job, Path.cwd()).model_dump_json()
    sys.stdout.buffer.write(response.encode("utf-8") + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
