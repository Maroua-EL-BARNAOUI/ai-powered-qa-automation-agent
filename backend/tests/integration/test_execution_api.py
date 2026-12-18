import importlib.util
import json
from datetime import timedelta
from pathlib import Path
from threading import Thread

import pytest
from sqlalchemy import select
from test_catalog_api import case_body

from qa_agent.execution.worker import Worker
from qa_agent.persistence.execution_models import RunJob
from qa_agent.persistence.models import now


@pytest.fixture
def demo(api, tmp_path):
    client, _ = api
    source = Path(__file__).resolve().parents[3] / "examples" / "cart_demo.py"
    spec = importlib.util.spec_from_file_location("local_qa_demo", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with module.ThreadingHTTPServer(("127.0.0.1", 0), module.DemoHandler) as server:
        settings = client.app.state.settings
        settings.demo_port = server.server_port
        settings.artifact_dir = tmp_path / "evidence"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Worker(settings, client.app.state.sessions)
        finally:
            server.shutdown()
            thread.join(timeout=5)


def approve(client, prefix, auth, kind, target_id):
    review = client.post(
        f"{prefix}/reviews",
        headers=auth("author"),
        json={
            "target_type": kind,
            "target_id": target_id,
        },
    )
    assert review.status_code == 201, review.text
    review_url = review.headers["Location"]
    reviewer = {**auth("reviewer"), "If-Match": review.headers["ETag"]}
    decision = client.patch(review_url, headers=reviewer, json={"decision": "approve"})
    assert decision.status_code == 200, decision.text
    assert decision.json()["target_type"] == kind


def prepare(api, project, *, key="CART-RUN", expected="3", approved=True, criterion_ids=None):
    client, auth = api
    prefix, feature, _ = project
    author = auth("author")
    case = client.post(
        f"{prefix}/cases",
        headers=author,
        json={
            **case_body(feature, key),
            "priority": "critical",
            "criterion_ids": criterion_ids,
        },
    )
    assert case.status_code == 201, case.text
    revision = case.json()["latest_revision_id"]
    approve(client, prefix, auth, "case_revision", revision)
    binding = client.post(
        f"{case.headers['Location']}/revisions/{revision}/bindings",
        headers=author,
        json={
            "schema_version": 1,
            "steps": [
                {"action": "open_route", "route": "cart"},
                {
                    "action": "fill",
                    "locator": {"by": "test_id", "value": "line-quantity"},
                    "value": "3",
                },
                {
                    "action": "click",
                    "locator": {"by": "role", "role": "button", "name": "Save cart"},
                },
                {"action": "open_route", "route": "cart"},
                {
                    "action": "assert_value",
                    "locator": {"by": "test_id", "value": "line-quantity"},
                    "expected": expected,
                },
            ],
        },
    )
    assert binding.status_code == 201, binding.text
    binding_id = binding.json()["id"]
    if approved:
        approve(client, prefix, auth, "automation_binding", binding_id)
    return {"case_revision_id": revision, "binding_id": binding_id}


def environment(api, project):
    client, auth = api
    prefix = project[0]
    env = client.post(
        f"{prefix}/environments",
        headers=auth("operator"),
        json={
            "slug": "demo-cart",
            "name": "Owned cart fixture",
            "target": "demo_cart",
        },
    )
    assert env.status_code == 201, env.text
    return env


def queue(api, project, env_id, selections, key="cart-run", scope=None):
    client, auth = api
    return client.post(
        f"{project[0]}/runs",
        headers={
            **auth("reviewer"),
            "Idempotency-Key": key,
        },
        json={
            "environment_id": env_id,
            "items": selections,
            "requirement_revision_ids": scope or [],
        },
    )


def test_real_chromium_records_pass_failure_and_private_evidence(api, project, demo):
    client, auth = api
    prefix = project[0]
    viewer = auth("viewer")
    env = environment(api, project).json()["id"]
    requirement = client.post(
        f"{prefix}/requirements",
        headers=auth("author"),
        json={
            "key": "REQ-CART-COVERAGE",
            "title": "Cart coverage",
            "text": "Save valid cart quantities.",
            "acceptance_criteria": [
                {"key": "QTY-SAVE", "description": "A valid quantity is saved."},
                {"key": "QTY-LIMIT", "description": "The upper limit is five."},
            ],
        },
    )
    assert requirement.status_code == 201, requirement.text
    requirement_revision_id = requirement.json()["latest_revision_id"]
    revision_url = f"{requirement.headers['Location']}/revisions/{requirement_revision_id}"
    criteria = client.get(revision_url, headers=viewer).json()["acceptance_criteria"]
    saved_criterion = next(item["id"] for item in criteria if item["key"] == "QTY-SAVE")
    size = [requirement_revision_id]
    passing = prepare(api, project, key="CART-PASS", expected="3", criterion_ids=[saved_criterion])
    failing = prepare(api, project, key="CART-MISMATCH", expected="4")
    queued = queue(api, project, env, [passing, failing], scope=size)
    assert queued.status_code == 202, queued.text
    run = queued.headers["Location"]
    assert (
        queue(api, project, env, [passing, failing], scope=size).json()["id"] == queued.json()["id"]
    )
    assert queue(api, project, env, [passing]).status_code == 409
    assert demo.work_once()
    summary = client.get(f"{run}/summary", headers=viewer).json()
    assert summary["state"] == "completed", summary
    items = client.get(f"{run}/items", headers=viewer).json()["items"]
    details = {
        item["status"]: client.get(f"{prefix}/attempts/{item['attempt_id']}", headers=viewer).json()
        for item in items
    }
    assert summary["counts"]["passed"] == summary["counts"]["failed"] == 1, details
    assert summary["pass_rate"] == summary["failure_rate"] == 0.5
    assert summary["coverage_scope_size"] == 2
    assert summary["required_coverage"] == summary["exercised_coverage"] == 0.5
    assert len(summary["critical_failures"]) == 1
    assert details["passed"]["steps"][-1]["status"] == "passed"
    failure = details["failed"]
    assert failure["error_code"] == "assertion_mismatch"
    assert failure["steps"][-1]["action"] == "assert_value"
    assert failure["duration_ms"] > 0
    attachments = {file["kind"]: file for file in failure["artifacts"]}
    assert attachments.keys() == {"console", "screenshot", "trace"}, failure
    png = client.get(attachments["screenshot"]["content_url"], headers=viewer)
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG\r\n\x1a\n")
    trace = client.get(attachments["trace"]["content_url"], headers=viewer)
    assert trace.status_code == 200 and trace.content.startswith(b"PK")
    logs = client.get(attachments["console"]["content_url"], headers=viewer)
    assert any("Cart quantity saved" in event["message"] for event in json.loads(logs.content))
    assert (
        client.get(attachments["screenshot"]["content_url"], headers=auth("outsider")).status_code
        == 404
    )
    assert not demo.work_once()


def test_run_gates_cancellation_and_environment_changes(api, project, demo):
    client, auth = api
    env = environment(api, project)
    env_id = env.json()["id"]
    selection = prepare(api, project, approved=False)
    assert queue(api, project, env_id, [selection]).json()["code"] == "run_selection_ineligible"
    approve(client, project[0], auth, "automation_binding", selection["binding_id"])
    queued = queue(api, project, env_id, [selection])
    run = queued.headers["Location"]
    cancel = client.post(f"{run}/cancel", headers=auth("reviewer"))
    assert cancel.status_code == 200 and cancel.json()["counts"]["cancelled"] == 1
    assert not demo.work_once()

    queued = queue(api, project, env_id, [selection], key="environment-change")
    changed = client.patch(
        env.headers["Location"],
        headers={
            **auth("operator"),
            "If-Match": env.headers["ETag"],
        },
        json={"target": "demo_cart"},
    )
    assert changed.status_code == 200, changed.text
    assert demo.work_once()
    interrupted = client.get(queued.headers["Location"], headers=auth("viewer")).json()
    assert interrupted["state"] == "interrupted" and interrupted["counts"]["skipped"] == 1


def test_expired_lease_is_fenced_and_browser_action_is_not_replayed(api, project, demo):
    client, auth = api
    env = environment(api, project).json()["id"]
    case = prepare(api, project)
    queued = queue(api, project, env, [case])
    claim = demo._claim()
    assert claim is not None
    task = demo._take_next(claim)
    assert task is not None
    with client.app.state.sessions.begin() as db:
        job = db.scalar(select(RunJob).where(RunJob.id == claim.job_id))
        job.lease_expires_at = now() - timedelta(seconds=1)
    assert demo._claim() is None
    assert demo._take_next(claim) is None
    run = client.get(queued.headers["Location"], headers=auth("viewer")).json()
    assert run["state"] == "interrupted" and run["counts"]["incomplete"] == 1
    attempt = client.get(f"{project[0]}/attempts/{task.attempt_id}", headers=auth("viewer")).json()
    assert attempt["status"] == "incomplete" and attempt["error_code"] == "worker_lease_expired"
