# Phase 4 · Approved Playwright execution

This phase runs approved test case revisions against the owned shopping-cart fixture. It implements versioned automation bindings, a durable queue, browser execution, evidence downloads, and deterministic summaries.

## Start the local services

Follow the [backend setup](phase-3-backend.md) for PostgreSQL and identity configuration. Run these commands from the repository root in PowerShell 7.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local\playwright'
.\.venv\Scripts\python.exe -m playwright install chromium
$env:QA_DATABASE_URL = Read-Host 'PostgreSQL database URL' -MaskInput
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m uvicorn qa_agent.api.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
~~~

Start the cart fixture in a second terminal.

~~~powershell
.\.venv\Scripts\python.exe .\examples\cart_demo.py
~~~

Start the worker in a third terminal from the same repository root. Keep the API and worker on the same database and use the same QA_DEMO_PORT and QA_ARTIFACT_DIR values. The API and worker read .env. A worker started in another terminal needs the database URL in that file or its own environment.

~~~powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local\playwright'
.\.venv\Scripts\python.exe -m qa_agent.execution.worker
~~~

Playwright uses a browser revision matched to its Python package. Install Chromium again when updating Playwright. [Playwright browser installation](https://playwright.dev/python/docs/browsers)

## Queue an approved test

1. Sign in with an API access token on the Swagger page at http://127.0.0.1:8000/docs. Import the [cart cases](../examples/cart-import.csv) or create a case by following the [Phase 3 walkthrough](phase-3-backend.md).
2. Create an environment through POST /api/v1/projects/{project_id}/environments as a Project Admin. Use target demo_cart. The target resolves to the loopback port configured by QA_DEMO_PORT, which defaults to 8765.
3. Submit the exact case revision for review and record a human decision. POST the [example binding](../examples/cart-minimum-binding.json) to the binding collection for that revision. The open_route action selects a registered route alias. A fill step can use a literal or a fixed demo quantity alias.
4. Submit a review with target_type automation_binding and the returned binding ID. Inspect the steps and approve that binding revision using the review ETag.
5. POST /api/v1/projects/{project_id}/runs as a QA Reviewer or Project Admin. Send an Idempotency-Key header and provide environment_id with either suite_id or explicit items containing both case_revision_id and binding_id. The queue accepts up to 25 cases. A suite run requires an approved, eligible revision and binding for each selected active case.
6. Poll the Location response header for progress, then open its /summary and /items subresources. An item lists its most recent attempt ID. Open the attempt to see ordered assertion outcomes, elapsed times, error details, and authorized artifact links.

The example binding sets quantity to 1, saves, reloads, and checks that the quantity persists. To exercise failure reporting, prepare a separate binding revision that expects a different value in the last step. Review that version and run it explicitly against the synthetic cart. The mismatch comes from the recorded browser assertion.

## Execution and evidence decisions

- **Registered target and typed actions.** The API accepts a target identifier. The pilot registers the loopback cart fixture and restricts browser requests to its registered routes. The runner permits accessible locators, validated field inputs, clicks, and assertions. It blocks redirects, downloads, WebSockets, and service workers in the browser context. Process-level network restrictions are planned for the container deployment. [Playwright browser context and routing](https://playwright.dev/python/docs/api/class-browsercontext)
- **Worker and runner isolation.** The API freezes the case, binding, and environment revisions in the same transaction as job creation. A separate process accepts validated JSON and runs Chromium with an isolated context per case. The worker passes an allowlist of environment variables, so the browser environment omits database, identity, and model credentials.
- **Recovery.** Worker claims use PostgreSQL row locking and a renewable lease. A worker that loses its lease cannot finalize an attempt. If browser progress is uncertain, the run is interrupted and the partial attempt is preserved. Cancellation during a case allows the active attempt to finish and stops further dispatch. A new authorized run is required to repeat uncertain work.
- **Evidence and metrics.** Attempts can provide screenshots and console events. Failed or errored attempts can also provide a Playwright trace. Assertions are persisted separately. The summary displays skipped, cancelled, incomplete, and errored cases separately from pass and failure rates. A run without assertion verdicts returns null rates. Requirement coverage becomes available with baselined requirements. [Playwright assertions](https://playwright.dev/python/docs/test-assertions), [Playwright tracing](https://playwright.dev/python/docs/api/class-tracing)
- **Private storage.** Evidence lives under QA_ARTIFACT_DIR, which defaults to the ignored .local/evidence directory. PostgreSQL stores owners, media types, sizes, and checksums. The API checks project visibility and records artifact download requests. This phase captures browser logs for synthetic demo data. Application-server log collection and artifact retention are future work.

## Run the tests

~~~powershell
$env:QA_TEST_DATABASE_URL = Read-Host 'Disposable PostgreSQL test database URL' -MaskInput
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local\playwright'
.\.venv\Scripts\python.exe -m pytest backend/tests -q
~~~

The integration suite applies migrations to isolated PostgreSQL schemas and starts the cart fixture on a temporary loopback port. It verifies browser assertions, approval gates, idempotent submission, cancellation, environment changes, expired leases, and private evidence access.
