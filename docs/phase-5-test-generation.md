# Phase 5 · Requirement analysis and generated test cases

This phase accepts versioned natural-language requirements, pauses when the model identifies a blocking ambiguity, and places generated positive, negative, boundary, and edge cases in the existing human review queue. Requirement links also feed browser-run coverage.

## Setup

Complete the [backend setup](phase-3-backend.md). Install the updated package and apply the new migration from the repository root in PowerShell 7.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
$env:QA_DATABASE_URL = Read-Host 'PostgreSQL database URL' -MaskInput
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
~~~

Start the API using the existing command. In a separate worker terminal, use your provider credentials from the environment and set the ID of a model enabled for Structured Outputs on your account. The API queues requests independently of the generation worker. The browser worker stays separate.

~~~powershell
$env:QA_LLM_API_KEY = Read-Host 'Model provider API key' -MaskInput
$env:QA_LLM_MODEL = Read-Host 'Structured Outputs model ID'
.\.venv\Scripts\python.exe -m qa_agent.application.generation_worker
~~~

The provider adapter uses the OpenAI Responses API and Pydantic Structured Outputs. It requests store=false, supplies no tools, sets a deadline, and disables automatic retries so the caller can decide whether to submit a new request after a failure. Only the selected requirement revision, its human-authored criteria, and the resulting analysis enter the model calls. Use authorized requirement content and keep credentials outside requirements. Provider data handling follows the applicable API configuration and account policy. [Structured Outputs](https://developers.openai.com/api/docs/guides/structured-outputs), [API data controls](https://developers.openai.com/api/docs/guides/your-data)

## Try the workflow

1. As a QA Author or QA Reviewer, POST the [cart requirement example](../examples/cart-llm-requirement.json) to /api/v1/projects/{project_id}/requirements. The response includes the latest requirement revision ID. The revision resource also returns acceptance criterion IDs.
2. POST to /api/v1/projects/{project_id}/generations with an Idempotency-Key header. Provide requirement_revision_id, feature_id, and optionally suite_id. Poll the workflow Location URL.
3. If the workflow reports awaiting_clarification, read its questions. Create a newer revision of the same requirement with the clarified behavior and any confirmed criteria. Send decision continue, the current pause_id, and clarified_requirement_revision_id to the workflow decisions endpoint.
4. When it reports awaiting_review, inspect each linked case and its pending review. Compare steps and expected results to the preserved source excerpt. A QA Reviewer or Project Admin can approve or reject each exact revision. If a case needs editing, create a new case revision and submit it for review. The workflow completes when its latest draft revisions have terminal review decisions.
5. To measure coverage, pass requirement_revision_ids when queuing a browser run. The run freezes the denominator and the approved case links at submission. Design coverage measures criteria linked to the latest approved versions of active project cases. Exercised coverage measures criteria linked to selected case revisions that produced a pass or fail in this run. Coverage is null when the scope has no baselined criteria.

Example generation request with synthetic identifiers.

~~~json
{
  "requirement_revision_id": "00000000-0000-4000-8000-000000000010",
  "feature_id": "00000000-0000-4000-8000-000000000002",
  "suite_id": null
}
~~~

## Implementation choices and limitations

- **Two structured stages.** Analysis extracts testable conditions and questions. Draft creation runs only after blocking questions are resolved. The service validates exact source excerpts and known criterion keys. A quoted source gives a reviewer a place to check the expectation. Human review decides whether the proposed behavior is correct.
- **Versioned provenance and human approval.** A generated case starts with origin generated, its requirement revision and quoted excerpt, and a pending review. Suggested acceptance criteria stay in the analysis until a QA author enters or confirms them in a requirement revision. Generated case descriptions contain proposed expectations. Actual verdicts come from the Playwright execution records.
- **Durable execution.** PostgreSQL stores workflow state and claims. A clarification creates a job tied to the new requirement revision. Lease expiry records an interrupted generation and fences stale results. Atomic publication prevents a failed model response or conflicting write from leaving a partial draft set.
- **Boundaries.** This release retrieves the one selected requirement from the database. Project-document retrieval, multi-source citations, and LangGraph orchestration are Phase 6 work. Use the generation worker with a real provider key for live model behavior. Automated tests use controlled model outputs and exercise the same persistence and review transitions.

## Test locally

Set QA_TEST_DATABASE_URL and PLAYWRIGHT_BROWSERS_PATH as described in the [browser execution guide](phase-4-browser-execution.md), then run the backend test suite.

~~~powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
~~~
