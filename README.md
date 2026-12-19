# AI-Powered QA Automation Agent

A QA workspace that takes a requirement from draft to review, runs approved browser tests, and connects failures to the evidence a QA engineer needs to investigate them.

The platform combines **FastAPI, React, Playwright, LangGraph, PostgreSQL, ChromaDB, and MCP**. Human approval controls which test revisions and automation bindings can run and which Jira drafts can be submitted.

![QA dashboard showing a completed Chromium run on the demo shopping cart](docs/images/dashboard.png)

## Quick start with Docker

Use Docker Desktop in Linux container mode or Docker Engine with Compose. Copy the example to .env.compose. Generate **two separate** hexadecimal passwords and set QA_POSTGRES_ADMIN_PASSWORD and QA_POSTGRES_PASSWORD in that local file. See the [deployment guide](docs/phase-9-deployment.md#start-the-stack) for PowerShell and password-generation commands.

```bash
cp .env.compose.example .env.compose
# Fill .env.compose before running Compose.
docker compose --env-file .env.compose up -d --build --wait --wait-timeout 150
```

Open [the dashboard](http://127.0.0.1:8080). Register an OpenID Connect client with the exact callback http://127.0.0.1:8080/api/v1/session/callback, then set the issuer, JWKS URL, API audience, client ID, and authorized operator subjects. The example identity settings let you check readiness and view the sign-in screen. See the [browser sign-in guide](docs/phase-8-dashboard.md#start-locally).

For separate Python and React development processes, follow the [backend walkthrough](docs/phase-3-backend.md) and the [dashboard guide](docs/phase-8-dashboard.md).

## Try the shopping-cart workflow

1. Sign in as a project operator, create a project, then create the feature CART and the suite REGRESSION under **Test cases**.
2. Import [cart-import.csv](examples/cart-import.csv). The three cases exercise quantities 1, 5, and 6 against the rule that quantities must be between 1 and 5.
3. Open CART-QTY-01 and request review of its current revision. After approval, add [the minimum-quantity browser binding](examples/cart-minimum-binding.json) through **New binding** and approve that binding separately.
4. Under **Test runs**, create a demo environment and queue CART-QTY-01 with the approved binding. Open the attempt to inspect assertions, timings, and the captured browser artifacts.
5. Open or generate the execution report and request an HTML or PDF export. The [reporting guide](docs/phase-6-knowledge-workflows.md) covers logs, findings, citations, and exports.

<details>
<summary>View a PDF report from a failed demo run</summary>

This export records a quantity assertion mismatch. It shows the failure, linked evidence, a cited requirement, and a finding awaiting review.

![PDF execution report showing a failed assertion, an undetermined finding, and its recorded evidence](docs/images/execution-report.png)

</details>

To try generation, enable the generation profile with your model configuration and use [the example cart requirement](examples/cart-llm-requirement.json) and [knowledge source](examples/cart-knowledge.md). Review clarification questions and generated drafts before using the cases. See the [generation guide](docs/phase-5-test-generation.md) and [knowledge guide](docs/phase-6-knowledge-workflows.md).

## Architecture

```mermaid
flowchart LR
    Browser["React dashboard"] --> API["FastAPI"]
    Client["MCP client"] --> MCP["MCP server"]
    API --> DB[("PostgreSQL")]
    MCP --> DB
    DB <--> Workers["LangGraph workflows and workers"]
    Workers <--> Index[("ChromaDB")]
    Workers --> Runner["Sandboxed Playwright"]
    Runner --> Cart["Local cart demo"]
    Workers --> Evidence[("Evidence storage")]
    Evidence --> API
```

FastAPI and MCP share project-scoped application services. PostgreSQL stores revisions, approvals, jobs, and outcomes. Workers consume durable jobs, apply the relevant workflow, and persist the result. See the [system architecture](docs/architecture.md) for the deployment boundaries, agent responsibilities, and transitions.

| Capability | Supported workflow |
| --- | --- |
| Case management | Version cases and organize them by feature and suite. Preview and validate CSV/XLSX imports before committing. |
| Requirement analysis and generation | Record acceptance criteria, pause on blocking questions, and review structured positive, negative, boundary, and edge cases. |
| Browser execution | Run approved revisions and bindings against the registered cart in Chromium. Inspect steps, failures, screenshots when captured, logs, and traces. |
| Retrieval and failure analysis | Index project sources, retrieve relevant passages, and review tentative diagnoses tied to observed evidence and citations. |
| Reporting | Compare pass and failure rates, coverage of selected requirements, and critical failures. Export versioned snapshots as HTML or PDF. |
| MCP and Jira Cloud | Read project-scoped cases, results, and Jira issues. Submit an approved bug draft using the revision reviewed by a human. |

## Tests and delivery

Set QA_TEST_DATABASE_URL to an isolated PostgreSQL database with permission to create temporary test schemas. Run these commands from the repository root.

```bash
cd backend
uv sync --locked --extra test
uv run --no-sync playwright install chromium
uv run --no-sync ruff check .
uv run --no-sync pytest -q -ra
```

The [CI workflow](.github/workflows/ci.yml) verifies migrations, Python unit and integration tests, the React build, and the running Compose stack. The [release workflow](.github/workflows/release.yml) builds versioned images for GitHub Container Registry after validation on a release tag. See the [deployment guide](docs/phase-9-deployment.md#automated-verification) for the Compose smoke test and release commands.

## Operating limits

- The registered browser target is the local checkout fixture, with typed actions and a limited route set.
- Coverage measures selected acceptance criteria and recorded verdicts. Pass and failure rates use passed and failed verdicts, with errors and other outcomes reported separately.
- AI findings can remain undetermined. Source citations support the interpretation, while the attempt, logs, and artifacts record the observed behavior.
- Use the provided local fixtures to verify the workflows. A live LLM, an identity provider, and Jira Cloud require their own configuration. Keep deployment credentials in environment variables or an external secret store.

## Project map

| Location | Contents |
| --- | --- |
| [backend/src/qa_agent](backend/src/qa_agent) | FastAPI and MCP adapters, application services, domain validation, persistence, workflow graphs, and browser execution |
| [backend/tests](backend/tests) | Pytest unit and integration tests |
| [frontend](frontend) | React dashboard |
| [deploy](deploy) | Container images, reverse proxy, database initialization, and smoke test |
| [examples](examples) | Shopping-cart fixture, import CSV, requirement, binding, and knowledge source |
| [docs](docs) | Current architecture, setup and operations guides, and original phase design records |
