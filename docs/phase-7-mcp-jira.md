# Phase 7 · Authenticated MCP and Jira Cloud

The MCP server exposes four project-scoped tools. Jira create requests pass through a separate worker after a human approves the exact draft revision.

## Configure and start

Install the project and apply the new migration from the repository root in PowerShell 7.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
$env:QA_DATABASE_URL = Read-Host 'PostgreSQL database URL' -MaskInput
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
~~~

Use the [backend setup](phase-3-backend.md) for PostgreSQL and OIDC. Configure the API and MCP processes with a Jira credential map in QA_JIRA_SITES. Only deployment-approved Atlassian Cloud site slugs in that map can be selected by a project administrator. For this release, use an Atlassian email and API token accepted by your Jira Cloud site's REST endpoint. Grant the account Browse Projects and Create Issues for the approved project. Keep credentials in the process environment of each service that needs Jira access, outside tracked files. [Jira basic authentication](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/), [Jira Cloud issue operations](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/)

~~~powershell
$qaJiraSite = Read-Host 'Jira Cloud site slug'
$qaJiraEmail = Read-Host 'Jira service-account email'
$qaJiraToken = Read-Host 'Jira API token' -MaskInput
$env:QA_JIRA_SITES = @{ $qaJiraSite = @{ email = $qaJiraEmail; token = $qaJiraToken } } | ConvertTo-Json -Compress
Remove-Variable qaJiraToken
.\.venv\Scripts\python.exe -m qa_agent.application.jira_worker
~~~

Start the REST API and MCP server in separate terminals with the relevant variables. Register the MCP URL as a distinct JWT audience in your identity provider. For a local test, use http://127.0.0.1:8001/mcp. Use an HTTPS resource URL for remote deployment and send it through a TLS reverse proxy.

~~~powershell
$env:QA_MCP_RESOURCE_URL = 'http://127.0.0.1:8001/mcp'
.\.venv\Scripts\python.exe -m uvicorn qa_agent.mcp.server:create_app --factory --host 127.0.0.1 --port 8001 --no-access-log
~~~

The SDK serves protected resource metadata for the MCP audience. Configure the identity provider to issue short-lived RS256 access tokens with that exact audience and the scopes the client may request. The MCP server verifies the bearer token on every HTTP request, checks the scope for each tool, and enforces the same project permissions as REST. [MCP transport authorization](https://modelcontextprotocol.io/specification/latest/basic/authorization), [MCP Python SDK authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/)

## Tool contracts

| Tool | Inputs | Required scope |
| --- | --- | --- |
| get_jira_issue | Project UUID and Jira issue key in the mapped project | jira:read |
| read_test_cases | Project UUID and optional suite, case key, cursor, and limit | cases:read |
| get_execution_results | Project UUID, run UUID, and optional cursor and limit | runs:read |
| create_approved_jira_bug | Project UUID and the exact approved draft revision UUID | jira:write and project reviewer permission |

The create tool queues a known draft and returns its submission status. Tool arguments do not carry Jira credentials or arbitrary issue bodies. Failures return safe problem codes and request identifiers. Repeated calls for the same draft revision observe the recorded submission.

## Review and send a bug

1. As a project administrator, PUT /api/v1/projects/{project_id}/jira-connection with site, project_key, and issue_type_id. Configure an issue type your Jira account can create. The worker checks required Jira fields before dispatch.
2. POST /jira-drafts in that project using a failed or errored attempt ID, a summary, expected and observed behavior, and reproduction steps. The draft links back to the observed attempt. Fetch its latest revision to inspect the exact destination and Atlassian Document Format payload.
3. Request a review for target_type jira_draft_revision and the draft revision ID. A QA Reviewer or Project Admin records a decision with the review ETag. Approval expires after 24 hours. Edits to the draft or destination require a new review.
4. Submit the approved revision through its REST submission endpoint with an Idempotency-Key or through create_approved_jira_bug. The worker rechecks permission, approval, expiry, and payload before issuing the request. The project admin can inspect audit events.
5. Poll the submission. When Jira confirms creation the status includes its issue key and URL. If a request may have reached Jira without confirmation, call the submission's reconcile endpoint. It searches the original mapped project for the exact correlation label and verifies the returned project and issue. A negative search preserves outcome_unknown because Jira search can be delayed. [Jira enhanced issue search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/)

The database guarantees a single submission record per draft revision and prevents another revision of the same draft from being sent while a previous result is uncertain or already created. The worker does not automatically send another create request after an ambiguous response. Advanced Jira custom fields and alternate authentication modes can be added through the adapter. Automated verification uses a simulated Jira Cloud HTTP endpoint with production-shaped responses. A live Jira test requires a configured sandbox project and a separately authorized test issue.
