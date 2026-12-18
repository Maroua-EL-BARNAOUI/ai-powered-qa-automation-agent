# AI-Powered QA Automation Agent

A QA platform designed to turn requirements into reviewable test cases, execute approved browser checks, and connect test failures to the evidence a QA engineer needs to investigate them.

## Project status

The backend supports OIDC access tokens, project-scoped roles, versioned test cases, reviews, and CSV/XLSX imports.

## Run the backend

Follow the [backend setup and API walkthrough](docs/phase-3-backend.md) and import the [sample cart cases](examples/cart-import.csv).

## Platform capabilities

- Manage versioned test cases and import CSV or XLSX files with a validation preview.
- Draft positive, negative, boundary, and edge cases from requirements and surface questions for QA review.
- Run approved tests in Playwright and preserve assertions, timings, logs, screenshots, and traces.
- Suggest causes for failures using recorded evidence and cite relevant project documents.
- Export execution summaries, failure rates, and requirements coverage as HTML or PDF.
- Publish reviewed bug reports to Jira Cloud via an approval-gated MCP tool.

## Architecture

FastAPI and the MCP server share Python application services and project permissions. PostgreSQL stores authoritative records and queues durable jobs. A worker coordinates LangGraph workflows, retrieves context from ChromaDB, and dispatches approved tests to an isolated Playwright runner. React provides the planned review and reporting interface.

The [Phase 1 architecture proposal](docs/phase-1-architecture.md) contains the system diagram, workflow gates, metric definitions, and delivery plan.

The [data model and repository design](docs/phase-2-data-and-layout.md) and [REST and MCP contracts](docs/phase-2-api-contracts.md) define how the platform will store and expose data.

## Example workflow

A shopping-cart requirement allows quantities from 1 through 5. A QA reviewer evaluates draft cases for quantities 1, 5, and 6 before approving the case revisions and browser steps. A run on a seeded demo cart will check the specified outcomes and capture the assertion evidence. If the requirement omits the behavior for an item going out of stock, the draft workflow asks for clarification before specifying an executable expectation.
