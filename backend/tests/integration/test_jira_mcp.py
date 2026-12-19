import json

import httpx
from fastapi.testclient import TestClient
from mcp.types import LATEST_PROTOCOL_VERSION
from pydantic import AnyHttpUrl
from test_execution_api import environment, prepare, queue

from qa_agent.application.jira_worker import JiraWorker
from qa_agent.domain.errors import Problem
from qa_agent.domain.identity import Identity
from qa_agent.domain.jira import JiraCredential
from qa_agent.integrations.jira_cloud import JiraCloud
from qa_agent.mcp.server import create_app as create_mcp_app


class FakeAtlassian:
    def __init__(self):
        self.writes = []
        self.fail_next_create = False

    def transport(self, request):
        assert request.url.host == "project-qa.atlassian.net"
        assert request.headers["authorization"].startswith("Basic ")
        path = request.url.path
        if path.endswith("/issuetypes/10004"):
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "fields": [
                        {"key": "summary", "required": True},
                        {"key": "description", "required": True},
                    ],
                },
            )
        if path.endswith("/jira-unexpected"):
            raise AssertionError("Unexpected route")
        if path.endswith("/issue/QA-1"):
            return httpx.Response(
                200,
                json={
                    "key": "QA-1",
                    "fields": {
                        "project": {"key": "QA"},
                        "summary": "Fixture bug",
                        "status": {"name": "Open"},
                        "priority": {"name": "Medium"},
                        "issuetype": {"name": "Bug"},
                    },
                },
            )
        if request.method == "POST" and path == "/rest/api/3/issue":
            fields = json.loads(request.content)["fields"]
            assert fields["project"]["key"] == "QA"
            assert fields["issuetype"]["id"] == "10004"
            assert fields["description"]["type"] == "doc"
            assert len(fields["labels"]) == 1
            self.writes.append(fields)
            if self.fail_next_create:
                self.fail_next_create = False
                raise httpx.ReadTimeout("Simulated lost response after Jira recorded the request.")
            return httpx.Response(201, json={"key": "QA-1"})
        if request.method == "POST" and path.endswith("/search/jql"):
            label = self.writes[-1]["labels"][0]
            query = json.loads(request.content)["jql"]
            assert label in query
            return httpx.Response(
                200,
                json={
                    "isLast": True,
                    "issues": [
                        {
                            "key": "QA-2",
                            "fields": {"project": {"key": "QA"}, "labels": [label]},
                        }
                    ],
                },
            )
        raise AssertionError(f"Unexpected fixture route {request.method} {path}")

    def client(self):
        return JiraCloud(
            {
                "project-qa": JiraCredential(
                    email="qa@example.test", token="test-fixture-credential"
                ),
            },
            httpx.Client(transport=httpx.MockTransport(self.transport)),
        )


class FixtureResourceVerifier:
    def verify(self, token):
        principals = {
            "viewer-read": ("viewer", {"cases:read", "runs:read", "jira:read"}),
            "reviewer-write": ("reviewer", {"jira:write"}),
            "author-write": ("author", {"jira:write"}),
            "outsider-read": ("outsider", {"cases:read"}),
        }
        if token not in principals:
            raise Problem(401, "authentication_required", "Token refused.")
        sub, scopes = principals[token]
        return Identity("https://issuer.example.test", sub, sub, scopes=frozenset(scopes))


def rpc(client, token, method, params, number=1):
    return client.post(
        "/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": LATEST_PROTOCOL_VERSION,
            "Mcp-Method": method,
            **({"Mcp-Name": params["name"]} if method == "tools/call" else {}),
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
        json={
            "jsonrpc": "2.0",
            "id": number,
            "method": method,
            "params": {
                **params,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": LATEST_PROTOCOL_VERSION,
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        },
    )


def call(client, token, name, **arguments):
    response = rpc(client, token, "tools/call", {"name": name, "arguments": arguments})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_jira_and_http_mcp_share_approval_dedup_and_review_permissions(api, project, demo):
    client, auth = api
    prefix = project[0]
    project_id = prefix.rsplit("/", 1)[-1]
    destination = FakeAtlassian()
    cloud = destination.client()
    client.app.state.jira_cloud = cloud
    payload = {"site": "project-qa", "project_key": "QA", "issue_type_id": "10004"}
    configured = client.put(f"{prefix}/jira-connection", headers=auth("operator"), json=payload)
    assert configured.status_code == 200, configured.text
    assert "token" not in configured.json()
    env = environment(api, project).json()["id"]
    case = prepare(api, project, key="CART-JIRA", expected="4")
    queued = queue(api, project, env, [case])
    run = queued.headers["Location"]
    assert demo.work_once()
    item = client.get(f"{run}/items", headers=auth("viewer")).json()["items"][0]
    assert item["status"] == "failed"
    attempt = item["attempt_id"]

    def draft(title):
        result = client.post(
            f"{prefix}/jira-drafts",
            headers=auth("author"),
            json={
                "attempt_id": attempt,
                "summary": title,
                "expected_result": "Quantity remains 4.",
                "observed_result": "The browser showed quantity 3.",
                "reproduction_steps": ["Open the demo cart.", "Save and reload the quantity."],
            },
        )
        assert result.status_code == 201, result.text
        return result.json()

    def review(revision):
        pending = client.post(
            f"{prefix}/reviews",
            headers=auth("author"),
            json={
                "target_type": "jira_draft_revision",
                "target_id": revision,
            },
        )
        assert pending.status_code == 201, pending.text
        approval = client.patch(
            pending.headers["Location"],
            headers={
                **auth("reviewer"),
                "If-Match": pending.headers["ETag"],
            },
            json={"decision": "approve"},
        )
        assert approval.status_code == 200 and approval.json()["expires_at"], approval.text

    initial = draft("Demo cart quantity mismatch")
    revision = initial["latest_revision_id"]
    url = f"{prefix}/jira-drafts/{initial['id']}/revisions/{revision}/submission"
    request_headers = {**auth("reviewer"), "Idempotency-Key": "jira-create-one"}
    empty_submission = client.get(url, headers=auth("viewer"))
    assert empty_submission.status_code == 200 and empty_submission.json() is None
    unaware = client.post(url, headers=request_headers)
    assert unaware.status_code == 409 and not destination.writes

    settings = client.app.state.settings.model_copy(
        update={
            "mcp_resource_url": AnyHttpUrl("http://127.0.0.1:9010/mcp"),
        }
    )
    with TestClient(
        create_mcp_app(settings, FixtureResourceVerifier(), destination.client()),
        base_url="http://127.0.0.1:9010",
    ) as mcp:
        assert rpc(mcp, None, "tools/list", {}).status_code == 401
        metadata = mcp.get("/.well-known/oauth-protected-resource/mcp")
        assert metadata.status_code == 200
        listed = rpc(mcp, "viewer-read", "tools/list", {})
        assert listed.status_code == 200, listed.text
        assert {tool["name"] for tool in listed.json()["result"]["tools"]} == {
            "get_jira_issue",
            "read_test_cases",
            "get_execution_results",
            "create_approved_jira_bug",
        }
        read = call(mcp, "viewer-read", "get_jira_issue", project_id=project_id, issue_key="QA-1")
        assert read["structuredContent"]["key"] == "QA-1"
        cases = call(
            mcp, "viewer-read", "read_test_cases", project_id=project_id, case_key="CART-JIRA"
        )
        assert cases["structuredContent"]["items"][0]["key"] == "CART-JIRA"
        run_results = call(
            mcp,
            "viewer-read",
            "get_execution_results",
            project_id=project_id,
            run_id=queued.json()["id"],
        )
        assert run_results["structuredContent"]["counts"]["failed"] == 1
        assert call(mcp, "outsider-read", "read_test_cases", project_id=project_id)["isError"]
        assert call(
            mcp,
            "viewer-read",
            "create_approved_jira_bug",
            project_id=project_id,
            draft_revision_id=revision,
        )["isError"]
        assert call(
            mcp,
            "reviewer-write",
            "create_approved_jira_bug",
            project_id=project_id,
            draft_revision_id=revision,
        )["isError"]
        review(revision)
        assert call(
            mcp,
            "author-write",
            "create_approved_jira_bug",
            project_id=project_id,
            draft_revision_id=revision,
        )["isError"]
        created = call(
            mcp,
            "reviewer-write",
            "create_approved_jira_bug",
            project_id=project_id,
            draft_revision_id=revision,
        )["structuredContent"]
        assert created["state"] == "queued" and not destination.writes
        assert client.post(url, headers=request_headers).json()["id"] == created["id"]
        worker = JiraWorker(client.app.state.sessions, cloud)
        assert worker.tick()
        saved_submission = client.get(url, headers=auth("viewer"))
        assert saved_submission.status_code == 200
        assert saved_submission.json()["issue_key"] == "QA-1"
        assert client.get(url, headers=auth("outsider")).status_code == 404
        repeated = call(
            mcp,
            "reviewer-write",
            "create_approved_jira_bug",
            project_id=project_id,
            draft_revision_id=revision,
        )["structuredContent"]
        assert repeated["issue_key"] == "QA-1" and len(destination.writes) == 1

    uncertain = draft("Demo cart reconciliation example")
    revision = uncertain["latest_revision_id"]
    review(revision)
    second_url = f"{prefix}/jira-drafts/{uncertain['id']}/revisions/{revision}/submission"
    assert client.post(second_url, headers=request_headers).json()["code"] == "idempotency_conflict"
    second = client.post(
        second_url, headers={**auth("reviewer"), "Idempotency-Key": "jira-create-two"}
    )
    assert second.status_code == 202, second.text
    destination.fail_next_create = True
    assert worker.tick()
    status_url = second.headers["Location"]
    assert client.get(status_url, headers=auth("viewer")).json()["state"] == "outcome_unknown"
    assert not worker.tick()
    assert len(destination.writes) == 2
    resolved = client.post(f"{status_url}/reconcile", headers=auth("reviewer"))
    assert resolved.json()["issue_key"] == "QA-2" and len(destination.writes) == 2
    cloud.close()
