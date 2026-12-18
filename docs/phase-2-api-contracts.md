# Phase 2 · REST and MCP contracts

**Status** — Proposed design. See the [data model and repository layout](phase-2-data-and-layout.md) for relationships and transaction rules. Examples use synthetic data and proposed responses.

## 1. Shared behavior

- REST routes are rooted at /api/v1. In the route tables, P stands for /api/v1/projects/{project_id}. Resource identifiers are UUIDs. Short keys such as CART-QTY-01 are human-facing, project-scoped identifiers.
- Public health checks return coarse health and readiness. Other routes require an access token for the API or an authenticated session established via OpenID Connect. The React deployment uses a same-origin secure, HttpOnly session cookie with CSRF protection for mutations. Remote MCP validates token issuer, intended resource, expiry, and declared scopes independently. Every operation authorizes project access at the service layer.
- A successful POST that creates a resource returns 201 and a Location header. Queued operations return 202 and a Location that clients can poll for the operation or resource. GET returns 200, PATCH returns the updated representation, and successful DELETE or membership removal returns 204. Run status is reported by the run resource and can be polled with backoff. [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110.html)
- Request bodies use strict Pydantic models and reject unknown fields. Project filters are explicit allowlists. Lists use an opaque, project- and filter-bound cursor with default limit 25 and maximum 100. Responses return items and next_cursor, which is null on the final page. A stable order includes the resource ID as a tiebreaker. Timestamps use RFC 3339 in UTC.
- Read an editable resource to get an ETag. Explicit mutations against a current version use If-Match, including case or requirement revision creation, draft updates, and review decisions. Missing If-Match yields 428. A stale tag yields 412 and requires the client to reload. Related state changes such as a stale import preview or an ineligible run selection yield 409.
- Require an Idempotency-Key for async operation creation, import commit, and Jira submission through REST. Match the key to the principal, project, operation, and canonical request body. A replay returns the stored response and resource URL. A different payload with the same key returns 409. Replay checks follow authorization and precede side effects. Keep keys for at least 24 hours. Durable uniqueness of protected operations continues after key expiry.
- REST errors use application/problem+json with type, title, status, detail, instance, code, request_id, and optional errors. Consistent exception handlers translate validation, permission, state, and upstream errors. Responses omit stack traces, raw upstream payloads, and confidential fields. [Problem Details RFC](https://www.rfc-editor.org/rfc/rfc9457.html), [FastAPI exception handlers](https://fastapi.tiangolo.com/tutorial/handling-errors/)

| HTTP status | Example code | Client behavior |
| --- | --- | --- |
| 400 | invalid_cursor | Restart pagination with the intended filters. |
| 401 | authentication_required | Obtain a valid session or access token. |
| 403 | permission_denied | The project is visible and the action requires a permission the caller lacks. |
| 404 | resource_not_found | The ID is unknown or outside the caller's authorized resource scope. |
| 409 | stale_import_preview, run_selection_ineligible, idempotency_conflict | Refresh the data or submit a new request with corrected inputs. |
| 412 / 428 | stale_version / version_required | Read the resource and use the latest ETag before retrying. |
| 413 / 415 | upload_too_large / unsupported_media_type | Use an accepted file within the stated limits. |
| 422 | validation_failed | Fix the fields in the problem details. |
| 429 / 503 | rate_limited / dependency_unavailable | Honor Retry-After when provided. Reuse the operation ID or idempotency key when applicable. |

~~~json
{
  "type": "urn:qa-agent:problem:validation_failed",
  "title": "Request validation failed",
  "status": 422,
  "detail": "The request contains an invalid priority.",
  "instance": "/api/v1/projects/00000000-0000-4000-8000-000000000001/cases",
  "code": "validation_failed",
  "request_id": "00000000-0000-4000-8000-000000000099",
  "errors": [
    {"path": ["body", "priority"], "code": "invalid_enum"}
  ]
}
~~~

## 2. Permission matrix

Project roles grant the permissions below. An instance operator can provision projects and assign their first administrator. Project membership and MCP transport scopes both apply to MCP calls, including calls made using a delegated client.

| Operation | Viewer | QA Author | QA Reviewer | Project Admin |
| --- | --- | --- | --- | --- |
| Read project cases, run results, reports, and authorized evidence | Yes | Yes | Yes | Yes |
| Manage features, suites, or draft content and request review | | Yes | Yes | Yes |
| Generate cases and answer workflow questions | | Yes | Yes | Yes |
| Approve or reject versions, review diagnoses, or approve Jira drafts | | | Yes | Yes |
| Start runs and cancel own runs | | | Yes | Yes |
| Cancel any project run | | | | Yes |
| Submit an approved Jira draft | | | Yes | Yes |
| Configure environments, membership, source indexing, and Jira mapping | | | | Yes |

QA Authors can prepare Jira drafts. A reviewer may submit a draft only after an approval exists for that exact revision. Demo accounts use separate author and reviewer roles to show the workflow. Audit records carry the human identity for review and submission.

## 3. Resources and routes

Success codes below use the conventions in §1. Phase numbers identify the first implementation target.

| Phase | Routes | Request and response contract |
| --- | --- | --- |
| 3 | GET /health/live and /health/ready | Return status only. Readiness reports 503 when a required dependency for the configured service is unavailable. |
| 3 | GET /api/v1/me and /api/v1/projects | Identity summary and visible projects with effective role. POST /api/v1/projects provisions a project with its initial administrator for an instance operator. |
| 3 | GET/PUT/DELETE P/members/{user_id} and GET P/members | Manage membership. PUT accepts role. Reject removal of the last active administrator. |
| 3 | GET/POST P/features and P/suites. PATCH their {id} resources | Accept key and name on create. PATCH updates name or archived state. |
| 3 | GET P/suites/{id}/cases. PUT/DELETE P/suites/{id}/cases/{case_id} | List, assign, or remove stable case memberships. PUT is idempotent. |
| 3 | GET/POST P/cases. GET/PATCH P/cases/{id} | List filters include feature_id, suite_id, priority, review_state, and archived. Create takes a stable key and initial revision fields. PATCH controls archiving. |
| 3 | GET/POST P/cases/{id}/revisions. GET P/cases/{id}/revisions/{revision_id} | List history or append an immutable revision. POST uses the current case ETag. The case summary includes latest_revision_id, approved_revision_id, and archive state. |
| 3+ | GET/POST P/reviews. GET/PATCH P/reviews/{id} | POST creates one pending review for target_type and target_id. Initially target_type is case_revision. Later phases add automation_binding, failure_analysis, and jira_draft_revision. PATCH applies approve or reject plus an optional rationale. Decisions on exact revisions are terminal. |
| 3 | POST P/import-batches. GET P/import-batches/{id} and P/import-batches/{id}/rows. POST P/import-batches/{id}/commit | Multipart preview accepts a single CSV or XLSX file and returns batch ID, expiry, counts, and state. Row listing shows proposed changes and validation messages. Commit applies a valid preview atomically and returns created or updated counts. |
| 4 | GET/POST P/environments. GET/PATCH P/environments/{id} | Create or update registered QA environment config. Admin submits a configured target identifier and fixture references. Reads expose safe metadata. Config changes create a new version. |
| 4 | GET/POST P/cases/{id}/revisions/{revision_id}/bindings. GET P/bindings/{id} | Create or read versioned typed Playwright steps. The MVP supports controlled location, input, click, and assertion operations. Submit binding for review through P/reviews. |
| 4 | GET/POST P/runs. GET P/runs/{id}. POST P/runs/{id}/cancel | Launch returns 202 and a run ID. GET includes state, counts, selected revision IDs, and links. Cancel returns 202 while cancellation is pending or 200 for an already terminal run. |
| 4 | GET P/runs/{id}/items and P/runs/{id}/items/{item_id}/attempts. GET P/attempts/{id} | Lists results and attempt history. Attempt detail includes timing, outcome, safe error fields, step results, and authorized artifact references. |
| 4 | GET P/artifacts/{id} and P/artifacts/{id}/content | Read metadata or stream authorized binary evidence with appropriate content type. Use 410 for expired evidence when the user is authorized to see its metadata. |
| 4 | GET P/runs/{id}/summary | Returns deterministic case counts, pass/failure rates, and critical outcomes. Coverage fields are null until supported by the requirements baseline. |
| 5 | GET/POST P/requirements. GET P/requirements/{id}. GET/POST P/requirements/{id}/revisions | Create requirement with title, text, and optional human-entered criteria. Append immutable requirement revisions with If-Match. |
| 5 | POST P/generations. GET P/workflows/{id}. POST P/workflows/{id}/decisions | Start drafts from requirement_revision_id. GET returns status, clarification questions, and available draft and review references. POST answers an active pause with pause_id and clarified_requirement_revision_id or ends the workflow. Case approvals use P/reviews. |
| 6 | GET/POST P/knowledge-sources. GET P/knowledge-sources/{id}. POST P/knowledge-sources/{id}/revisions. POST P/knowledge-sources/{id}/retire | Add a supported document or a reference to a platform-owned source revision. Create or update accepts only the declared input kinds and scope. Read includes index state and safe errors. Retire removes the source from active retrieval. |
| 6 | GET P/attempts/{id}/analyses. POST P/attempts/{id}/analyses | View existing findings or queue analysis again for a failed or errored attempt. Findings include category, rationale, verification step, review state, and source and evidence references. |
| 6 | GET/POST P/runs/{id}/reports. GET P/reports/{id}. GET/POST P/reports/{id}/exports. GET P/report-exports/{id} | Queue report generation or export. Snapshot stores counts, fractions, coverage numerators and denominators, and critical outcomes. Exports accept html or pdf and return a private artifact ID when ready. |
| 7 | GET/PUT P/jira-connection. GET P/jira/issues/{issue_key} | Configure or inspect the approved project mapping. Read issues by key with a bounded safe field set. A secret reference can be set by an administrator and responses omit credentials. |
| 7 | GET/POST P/jira-drafts. GET P/jira-drafts/{id}. GET/POST P/jira-drafts/{id}/revisions | Draft creation starts from attempt_id and safe bug fields. Revision writes use the draft ETag. The human reviews the exact revision and Jira destination through P/reviews. |
| 7 | POST P/jira-drafts/{id}/revisions/{revision_id}/submission. GET P/jira-submissions/{id} | Queue creation from a valid approved draft. Status is queued, submitting, created, failed, or outcome_unknown. When created, return the Jira issue key and URL. |
| 7 | GET P/audit-events | Project admin can inspect paginated audit entries by action, resource, and time interval. |

## 4. Example requests

### Create a test case

POST P/cases creates a draft. Feature, criteria, and suite IDs must belong to the same project. A case key matches uppercase letters, digits, and hyphens, with 2 to 64 characters. Priority is critical, high, medium, or low. Category is positive, negative, boundary, edge, or other. Array order defines step order.

~~~json
{
  "key": "CART-QTY-01",
  "feature_id": "00000000-0000-4000-8000-000000000002",
  "description": "Accept the minimum cart quantity",
  "preconditions": "Seed a cart with one line item at quantity 2 and five units available.",
  "steps": [
    {"instruction": "Set the quantity field to 1."},
    {"instruction": "Save the cart and reload the page."}
  ],
  "expected_result": "The line item still shows quantity 1 after reload.",
  "priority": "high",
  "category": "boundary"
}
~~~

The create response carries case id, key, latest_revision_id, approved_revision_id (null initially), and archived (false initially). To review, POST P/reviews with target_type set to case_revision and target_id set to latest_revision_id. To approve, PATCH the resulting review with decision set to approve and its current ETag.

### Propose a browser binding

POST P/cases/{id}/revisions/{revision_id}/bindings accepts schema_version and an ordered steps array. Every step has action and an action-specific set of fields. Version 1 supports open_route with a registered route alias, fill with a locator and a literal value or fixture reference, click with a locator, and assert_value or assert_text with a locator and expected value. Locators use registered test IDs or accessible roles and names. Review the binding before run selection.

~~~json
{
  "schema_version": 1,
  "steps": [
    {"action": "open_route", "route": "cart"},
    {"action": "fill", "locator": {"by": "test_id", "value": "line-quantity"}, "value": "1"},
    {"action": "click", "locator": {"by": "role", "role": "button", "name": "Save cart"}},
    {"action": "open_route", "route": "cart"},
    {"action": "assert_value", "locator": {"by": "test_id", "value": "line-quantity"}, "expected": "1"}
  ]
}
~~~

### Import preview format

The first XLSX worksheet and UTF-8 CSV both use the same header. The feature_key and optional suite_key identify existing resources. Fields use quoted newline-delimited steps. Duplicate case keys in one file produce row errors. Updating an existing case uses a new revision. If a suite key is included, the committed import adds that suite membership.

~~~csv
key,feature_key,suite_key,description,preconditions,steps,expected_result,priority,category
CART-QTY-01,CART,REGRESSION,Accept minimum quantity,Cart starts at quantity 2,"Set quantity to 1.
Save and reload.",Quantity is 1 after reload.,high,boundary
~~~

Initial limits are 5 MiB and 1,000 data rows per file, with parser limits on expanded XLSX content. A preview expires after 24 hours. Commit a corrected file by creating a new preview. An invalid preview reports row numbers and field codes and can never commit.

### Queue an approved run

POST P/runs requires an Idempotency-Key. Input uses exactly one of suite_id or items. Suite selection resolves eligible case revisions and reports ineligible cases as a conflict before queueing. An explicit item pins both a case_revision_id and binding_id. requirement_revision_ids is optional and defaults to an empty coverage scope. The coverage input becomes available in Phase 5.

~~~json
{
  "environment_id": "00000000-0000-4000-8000-000000000003",
  "items": [
    {
      "case_revision_id": "00000000-0000-4000-8000-000000000004",
      "binding_id": "00000000-0000-4000-8000-000000000005"
    }
  ],
  "requirement_revision_ids": [
    "00000000-0000-4000-8000-000000000008"
  ]
}
~~~

A proposed 202 response acknowledges scheduling only. Recorded outcomes are available after browser execution.

~~~json
{
  "id": "00000000-0000-4000-8000-000000000006",
  "state": "queued",
  "selected_case_count": 1,
  "status_url": "/api/v1/projects/00000000-0000-4000-8000-000000000001/runs/00000000-0000-4000-8000-000000000006"
}
~~~

Run state progresses from queued to running and then completed, cancelled, or interrupted. A completed run can contain passed, failed, errored, or skipped case results. The evidence contract includes attempt outcome, observed assertions, timings, and safe artifact links. Metrics serialize fractions between 0 and 1 or null when the respective denominator is zero. UI and export format the fraction as a percentage.

## 5. MCP tool contracts

Expose authenticated Streamable HTTP at /mcp. Pydantic models specify input and structured output. Enforce both a tool-specific scope and the application permission. Read tools return bounded summaries. Use the same application services as REST. [MCP tools specification](https://modelcontextprotocol.io/specification/latest/server/tools), [MCP Python SDK authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/)

| Tool | Input | Output and access |
| --- | --- | --- |
| **get_jira_issue** | project_id, issue_key | Safe Jira issue metadata restricted to the project's mapped Jira project. Scope jira:read. |
| **read_test_cases** | project_id, optional suite_id, optional case_key, optional cursor, limit from 1 to 25 | Matching case summaries and approved revision references with next_cursor. Scope cases:read. |
| **get_execution_results** | project_id, run_id, optional cursor, limit from 1 to 25 | Run state, outcome counts, case-attempt summaries, and authorized evidence references. Scope runs:read. |
| **create_approved_jira_bug** | project_id, draft_revision_id | Submission ID and status, with Jira key and URL when available. Scope jira:write, project submission permission, and a valid stored human approval for the exact draft revision. The stable revision ID makes replays observe the same submission. |

The Jira tool receives no raw mutation payload. Tool output errors use a stable code and request_id, with safe guidance. Examples include approval_required, permission_denied, resource_not_found, upstream_rate_limited, and outcome_unknown. Return protocol-level errors for invalid MCP messages and tool-result errors for expected application failures. The tool may be called again with the same draft revision to read the existing submission status.

## 6. Contract checks during implementation

Phase 3 will validate runtime OpenAPI for case management, import, errors, pagination, and review actions. Integration checks verify unauthorized project isolation, stale edits, duplicate import rows, and idempotent commits. Later phases add run approval checks, immutable report snapshots, valid evidence references, source access, Jira approval enforcement, and recovery from an uncertain external write.
