# Phase 6 · Knowledge retrieval, agents, and reports

This phase adds project-scoped retrieval in ChromaDB, LangGraph orchestration, evidence-backed failure hypotheses, and immutable report snapshots exported as HTML or PDF.

## Start the services

From the repository root, install the backend and apply the database migration using the existing PostgreSQL and identity settings.

~~~powershell
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
$env:QA_DATABASE_URL = Read-Host 'PostgreSQL database URL' -MaskInput
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
~~~

Run Chroma on loopback in a separate terminal and set QA_CHROMA_URL to http://127.0.0.1:8011 in the generation and analysis worker environments.

~~~powershell
$env:ANONYMIZED_TELEMETRY = 'FALSE'
.\.venv\Scripts\chroma.exe run --path .\.local\chroma --host 127.0.0.1 --port 8011
~~~

Start the API, cart fixture, and browser worker as described in the [browser execution guide](phase-4-browser-execution.md). Run the [generation worker](phase-5-test-generation.md) with the configured model, and start the analysis worker in a separate terminal. The latter handles indexing, post-run analysis, and report export. It uses the same database, artifact directory, and browser installation as the browser worker.

~~~powershell
$env:PLAYWRIGHT_BROWSERS_PATH = Join-Path (Get-Location) '.local\playwright'
.\.venv\Scripts\python.exe -m qa_agent.application.analysis_worker
~~~

Local retrieval defaults to a lightweight lexical embedding for reproducible testing. It retrieves overlapping terms and can miss paraphrases. To use semantic embeddings, set the same QA_EMBEDDING_MODEL and provider credentials in both workers. A change of embedding model changes the index namespace, so revise and reindex sources for the new model. PostgreSQL preserves source revisions across index rebuilds. [Chroma Python client](https://docs.trychroma.com/reference/python/client), [Chroma metadata filtering](https://docs.trychroma.com/docs/querying-collections/metadata-filtering)

## Try retrieval and reporting

In the local Swagger page, use the API under /api/v1/projects/{project_id}.

1. As a Project Admin, post to /knowledge-sources with kind document, a title, and the text of the [cart specification](../examples/cart-knowledge.md). For kind requirement, test_case, or report, provide the reference_id of a versioned requirement, an approved case revision, or a ready report instead. Poll the returned source resource until its version is ready.
2. Generate cases from a requirement. The generation workflow shows the source revision and excerpt behind any retrieved context it cited. Case citations are also available from /cases/{id}/revisions/{revision_id}/citations. The current requirement governs and unresolved contradictions go through the clarification workflow.
3. Run an approved browser case. The analysis worker follows the completed attempt records and prepares an initial report. To investigate a failed attempt, attach a redacted application-log excerpt through /attempts/{id}/logs and request another analysis through /attempts/{id}/analyses. Use the returned finding resource to inspect evidence IDs and citations. A QA Reviewer can confirm, reject, or correct the finding using its ETag.
4. Open /runs/{id}/reports. Request a new version after a new diagnosis or review. On the ready report, post an HTML or PDF export request to /reports/{id}/exports and poll the returned export. Download the file through its authorized content route. REST jobs use Idempotency-Key when requested by the contract.

## Agent responsibilities and safeguards

| LangGraph node | Inputs and output | Transition |
| --- | --- | --- |
| Requirement Analysis | Requirement revision and scoped knowledge excerpts become structured criteria and questions. | A blocking question interrupts the graph. Providing a new revision through the authorized workflow endpoint resumes it. |
| Test Case Generation | Testable criteria, source context, and the versioned requirement become grounded case drafts. | PostgreSQL saves drafts and pending review records atomically. The application owns the human review gate. |
| Test Execution | An approved run claim dispatches its frozen revisions to the deterministic browser process. | Completed or interrupted runs queue post-run work using their persisted outcomes. |
| Failure Analysis | Failed or errored attempts, recorded steps, submitted app logs, and authorized retrieval context support tentative findings. | Findings link to current attempt records. Unknown causes remain undetermined. |
| Reporting | A terminal run, frozen coverage, and ready findings produce a versioned report and recommended QA checks. | Authorized users export the same snapshot as HTML or PDF. |

LangGraph stores clarification checkpoints in a PostgreSQL infrastructure schema separate from the application tables. The generation worker needs permission to create that schema at initial setup. Application rows separately authorize and record approvals, retries, and jobs. Graph replay does not issue a browser action or recreate cases without a current database lease. [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)

Chroma holds vectors and version identifiers. The application checks project membership and active revisions in PostgreSQL before exposing retrieved text. Retiring a source removes it from future retrieval while preserving its historical citations. Source files are selected explicitly by a Project Admin. Index and artifact retention can be configured operationally in a later deployment phase.

Diagnostic model output references recorded evidence IDs. Documentation can establish expected behavior. A current attempt's recorded assertion or log provides observed behavior. Submitted application logs record who attached them and remain user-supplied evidence. Known secret forms are redacted before indexing or submitting log excerpts. A model outage or a response with unsupported evidence IDs falls back to a conservative finding. The automatic worker uses the optional model for up to three failures per run. Additional failures get deterministic findings and can be analyzed again individually.

The report stores the metrics and findings visible at generation time. HTML escapes recorded text. The PDF prints the same HTML in offline Chromium with JavaScript disabled. Exports contain no live resource loads and the API serves them under project authorization. [Playwright PDF](https://playwright.dev/python/docs/api/class-page#page-pdf)
