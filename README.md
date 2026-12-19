# AI-Powered QA Automation Agent

A QA platform designed to turn requirements into reviewable test cases, execute approved browser checks, and connect test failures to the evidence a QA engineer needs to investigate them.

## Project status

The platform supports authenticated project access, versioned cases, CSV/XLSX imports, approved Chromium runs, and structured test generation. ChromaDB and LangGraph support scoped retrieval and evidence-backed reporting. The React dashboard brings review, execution, investigation, and reporting into a project workspace.

## Run the backend

Follow the [Phase 3 setup and API walkthrough](docs/phase-3-backend.md) to configure PostgreSQL and OIDC, apply the migration, start the API, and import the [sample shopping-cart cases](examples/cart-import.csv).

Follow the [Phase 4 browser execution guide](docs/phase-4-browser-execution.md) to start the demo target and worker and run an approved test in Chromium.

Follow the [Phase 5 generation guide](docs/phase-5-test-generation.md) to configure the generation worker, submit a requirement, resolve ambiguity, and review model-generated drafts.

Follow the [Phase 6 knowledge and reporting guide](docs/phase-6-knowledge-workflows.md) to index project sources, investigate failures, and export reports.

Follow the [Phase 7 MCP and Jira guide](docs/phase-7-mcp-jira.md) to configure access scopes and submit a human-approved bug.

Follow the [Phase 8 dashboard guide](docs/phase-8-dashboard.md) to configure browser sign-in and run the React workspace.

Follow the [Phase 9 deployment guide](docs/phase-9-deployment.md) to start the stack with Docker Compose, run the verification checks, and publish versioned images.

## Dashboard preview

![Project overview after an approved Chromium test passed on the demo shopping cart](docs/images/dashboard.png)

## Platform capabilities

- Manage versioned test cases and import CSV or XLSX files with a validation preview.
- Draft positive, negative, boundary, and edge cases from requirements and surface questions for QA review.
- Run approved tests in Playwright and preserve assertions, timings, browser logs, screenshots, and traces. Available for the demo target.
- Suggest causes for failures using recorded evidence and cite relevant project documents.
- Export execution summaries, failure rates, and requirements coverage as HTML or PDF.
- Publish reviewed bug reports to Jira Cloud via an authenticated, approval-gated MCP tool.

## Architecture

FastAPI and the MCP server share Python application services and project permissions. PostgreSQL stores authoritative records and queues durable jobs. A worker coordinates LangGraph workflows, retrieves context from ChromaDB, and dispatches approved tests to an isolated Playwright runner. React uses the same FastAPI contracts with an OIDC-backed browser session.

The [Phase 1 architecture proposal](docs/phase-1-architecture.md) contains the system diagram, workflow gates, metric definitions, and delivery plan.

The [Phase 2 data model and repository design](docs/phase-2-data-and-layout.md) defines database tables and transaction boundaries. The [Phase 2 REST and MCP contracts](docs/phase-2-api-contracts.md) specify routes, permissions, and example requests.

## Example workflow

A shopping-cart requirement allows quantities from 1 through 5. The included CSV contains cases for quantities 1, 5, and 6. After importing the cases, approve a case revision and its automation binding. Queue the case in Chromium and inspect the results and evidence in the dashboard.
