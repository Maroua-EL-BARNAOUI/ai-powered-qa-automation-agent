# AI-Powered QA Automation Agent

## Phase 1 · Requirements analysis and architecture proposal

**Status** — Proposed for review. This phase defines system behavior and architecture. Phase 2 will specify the database schema, repository layout, and API contracts after approval.

## 1. Product scope and acceptance criteria

| Capability | Phase 1 acceptance criteria for the completed platform |
| --- | --- |
| Test case management | QA can import CSV and Excel XLSX files, preview the proposed changes, and correct row-level validation errors before committing. QA can organize cases by feature and suite and manage a stable test ID, description, preconditions, ordered steps, expected results, and priority. Historical runs retain the case revision they executed. |
| AI test design | Given a natural-language requirement, the system proposes applicable positive, negative, boundary, and edge cases, links them to the requirement revision and authorized source passages, and identifies gaps or conflicting rules. QA can edit, approve, or reject a specific revision. |
| Automated execution | QA can request a run of approved revisions with reviewed browser automation bindings. Playwright records assertion outcomes, elapsed time, error details, browser logs, and policy-controlled screenshots and traces. Authorized users can retrieve the results and evidence by run and case. |
| Failure analysis | Each failed or errored result can receive an evidence-linked hypothesis with a category, suggested verification step, and QA review status. Categories are application defect, test script issue, environmental issue, and undetermined. |
| Reporting | A run summary shows reproducible metrics, critical failures, and actionable follow-up. The same report snapshot can be exported as HTML or PDF. |
| Knowledge base | Project documentation, requirements, test cases, and prior reports can be indexed. Requirement analysis, test generation, and failure analysis retrieve access-scoped context and display versioned source citations. |
| Agent orchestration | LangGraph coordinates the five specialized agents and persists review pauses. Saved test cases can also enter a run directly through the application service. |
| Jira and MCP | Authorized clients can retrieve Jira issues, read test cases, retrieve execution results, and create a Jira bug from an explicitly approved draft. Both access checks and Jira issue creation are auditable. |

The first end-to-end demo will use a small, project-owned shopping-cart application with resettable synthetic fixtures. Initial browser execution targets Chromium and approved non-production environments. The initial knowledge-base inputs are Markdown or plain-text documentation plus platform-owned requirements, cases, and reports. The Jira adapter targets Jira Cloud. These defaults keep the demo reproducible and provide a clear integration baseline.

Browser automation depends on stable locators and reproducible test data. Live application-log correlation depends on a project supplying an authorized log source and a shared request or run identifier. AI draft quality depends on requirement clarity and available evidence, so QA review remains part of the workflow. The first release supports Excel XLSX and a small typed action set. Broader document formats, browsers, and steps will require additional parsing, execution, and verification work.

## 2. System architecture

~~~mermaid
flowchart LR
    QA[QA user] --> UI[React dashboard]
    UI --> API[FastAPI]
    Client[MCP client] --> MCP[MCP server]
    API --> Services[Python application services]
    MCP --> Services
    Services --> DB[(PostgreSQL)]
    Worker[Job and workflow worker] --> Services
    Worker --> Graph[LangGraph workflow]
    Worker --> Runner[Isolated Playwright runner]
    Runner --> Target[Approved QA environment]
    Worker --> Evidence[(Private evidence storage)]
    Worker --> Index
    Graph --> Index[(ChromaDB search index)]
    Graph --> Model[Configured model provider]
    Services --> Jira[Jira Cloud]
    Services --> Evidence
~~~

| Decision | Rationale and trade-off |
| --- | --- |
| **Modular Python backend with FastAPI, React, and an MCP adapter** | Keep case management, approvals, execution, reporting, retrieval, and Jira operations in application services. REST and MCP call those same services, so a caller gets the same policy checks across both transports. Repositories and external adapters sit behind narrow interfaces, so business rules and tests can use real PostgreSQL or controlled substitutes where appropriate. React provides a dedicated UI for diffs, review queues, run status, evidence, and exports. |
| **Pydantic at system boundaries** | Validate request bodies, imports after parsing, automation definitions, agent outputs, and MCP arguments before they reach business logic. Domain services enforce cross-record invariants such as approval of a matching revision. Map validation errors, authorization failures, stale state, and upstream failures to typed responses with a correlation ID. [LangChain structured output](https://docs.langchain.com/oss/python/langchain/structured-output) |
| **PostgreSQL for durable state and initial job queue** | Cases, requirement links, approvals, run snapshots, job claims, and audit events need transactions. Queue an execution request in the same transaction as its run record. Job workers claim rows using short locking transactions, then do expensive work outside the transaction. This avoids an extra queue service for the portfolio deployment. Queue depth and contention will determine when a dedicated broker is worthwhile. [PostgreSQL queue-style row locking](https://www.postgresql.org/docs/current/sql-select.html#SQL-FOR-UPDATE-SHARE) |
| **Separate worker and isolated Playwright runner** | Keep request handling responsive and give browser work its own resource and network limits. The worker claims work and persists evidence, while the runner receives a narrow, validated job and environment-specific fixture credentials. Fresh browser contexts give each case its own session. Browser contexts are paired with process or container boundaries for resource and network enforcement. [FastAPI background-task guidance](https://fastapi.tiangolo.com/tutorial/background-tasks/#caveat), [Playwright browser contexts](https://playwright.dev/python/docs/api/class-browsercontext) |
| **LangChain for model calls and LangGraph for workflow state** | A model adapter lets us change providers and test against local fixtures. LangGraph checkpoints resumable workflows in PostgreSQL. Application services own approval decisions and authorize resume requests. The graph can use references to durable records, keeping large artifacts out of checkpoints. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence) |
| **ChromaDB for retrieval, private storage for artifacts** | ChromaDB supports metadata filters that narrow search to a project and source scope. Keep authoritative document and access metadata in PostgreSQL and verify access again after retrieval. Use a private local volume for artifacts in the demo and a storage interface that can support object storage on deployment. Binary traces and reports stay outside the relational database. [ChromaDB metadata filtering](https://docs.trychroma.com/docs/querying-collections/metadata-filtering) |
| **Docker Compose, Pytest, and GitHub Actions** | Compose gives the application, workers, database, vector index, and demo target repeatable local environments. Pytest covers domain rules and integration boundaries with real PostgreSQL, ChromaDB, and Chromium where their behavior matters. CI uses controlled model and Jira responses so pull-request checks can run without external credentials. |

## 3. Test lifecycle and execution reliability

1. **Capture and review.** Imports accept UTF-8 CSV and XLSX. Validate headers, required fields, priorities, file limits, and duplicates before committing the batch. Present updates to existing test IDs explicitly and retain revision history. Imported and generated cases use the same review rules. Changing a reviewed revision creates a new draft.
2. **Bind to browser automation.** A case can be approved as a manual test. To become executable it also needs a reviewed binding to a small set of typed Playwright steps, such as opening a known relative route, filling a field, clicking a button, or asserting visible text. Store secrets as fixture references. A run request freezes the case revision, automation revision, environment, and selection of cases. Execute only when an authorized user requests a run and the case, binding, and environment satisfy policy.
3. **Execute and preserve evidence.** A job lease and attempt ID allow detection of a stalled worker and prevent stale completion writes. Record results per case and per attempt. A successful browser assertion yields a pass. An assertion mismatch yields a failure. A runner or setup problem yields an error with evidence, where available. Record skipped and cancelled cases explicitly. Interruption after a potentially mutating step leaves an incomplete attempt and requires a fresh run with reset fixtures. Explicit reruns preserve earlier attempts.
4. **Capture artifacts.** Store timestamped step results, structured error details, durations, browser console events, and permitted screenshots or traces. Include an application log excerpt when an authorized source can correlate it to the run by request ID, test fixture, or timestamp. Python context traces capture browser operations and network activity, so persist assertion outcomes separately. Persist the artifact reference after its upload succeeds and surface capture errors alongside the outcome. [Playwright tracing](https://playwright.dev/python/docs/api/class-tracing), [Playwright screenshots](https://playwright.dev/python/docs/screenshots)

## 4. Agent responsibilities and transitions

| Agent | Input | Responsibility and output | Transition |
| --- | --- | --- | --- |
| Requirement Analysis | Requirement revision, authorized project context | Extract testable acceptance criteria, identify ambiguity and gaps, and return clarification questions with source references. | Blocking ambiguity pauses for QA clarification. A clarified revision is analyzed again. Testable criteria go to Test Case Generation. |
| Test Case Generation | Criteria, available context, existing case summaries | Produce validated case drafts with type, steps, expected result, priority, coverage links, and citations. Flag cases that need more information or a manual procedure. | Pause for edit, approve, or reject. Approval makes the revision eligible for execution once the binding is reviewed. Run initiation requires a separate request. |
| Test Execution | Authorized run ID, frozen approved revisions and bindings, configured environment | Dispatch or look up the durable Playwright job and return stored outcomes and evidence references. This node uses deterministic application services. | Failed and errored results go to Failure Analysis. All other results proceed to Reporting. |
| Failure Analysis | Observed result, step logs, available application logs, relevant authorized prior context | Propose a cause category, evidence references, limitations, and a verification step. Return undetermined when evidence is insufficient. A QA reviewer can confirm or correct the hypothesis. | Persist the analysis and proceed to Reporting. A QA user can independently review a proposed Jira draft. |
| Reporting | Saved run snapshot, requirement links, evidence and analysis references | Produce computed metrics, list critical cases, and generate an evidence-linked narrative and recommended actions. | Publish a report version for viewing or export. A later diagnosis review can produce a new report revision. |

Generation and execution are separate entry points so teams can run an existing approved suite without invoking a model. Review nodes record decisions through the authorized application service. A resumed LangGraph node can run from its beginning, so pause nodes use stable review IDs and durable operations are idempotent. If the model or vector index is unavailable, the app preserves existing execution outcomes, surfaces the unavailable capability, and can publish a deterministic report. [LangGraph interrupt and replay behavior](https://docs.langchain.com/oss/python/langgraph/interrupts)

## 5. Evidence, retrieval, and metrics

- **Retrieval and citations.** Chunk documents by section and retain a stable source ID, revision, and section or page anchor. Reindex changed sources, remove superseded entries from active search, and preserve historical citations subject to the retention policy. Filter by project and approved source scope in ChromaDB, then recheck access and revision status against authoritative records before sending excerpts to the model. Store cited passages or references with generated drafts and hypotheses so a reviewer can open the supporting source. [ChromaDB metadata filtering](https://docs.trychroma.com/docs/querying-collections/metadata-filtering)
- **Diagnostic rules.** Findings cite evidence from the current attempt. Retrieved requirements establish expected behavior and earlier reports provide comparison context. Treat a locator timeout alone as undetermined. Correlated app errors, a documented locator change, or a verified service-health failure may support different categories. Keep observations and hypotheses as distinct fields and retain review status in reports. Validate that every referenced source or evidence ID was available to that analysis.
- **Pass and failure rates.** Count one outcome per selected case from its most recent attempt at the report cutoff. A case with no attempt, or an unfinished attempt at the cutoff, counts as incomplete unless the run explicitly marked it skipped or cancelled. Pass rate is passed cases divided by passed plus failed cases. Failure rate uses failed cases over that same denominator. Display raw counts for passed, failed, errored, skipped, cancelled, and incomplete cases so the totals reconcile. Show “N/A” when there were zero pass or fail results. Flag critical-priority cases with failed or errored outcomes for review.
- **Coverage.** Define requirements coverage as in-scope, versioned acceptance criteria linked to at least one approved case divided by all in-scope acceptance criteria. Also report exercised coverage using criteria linked to a case that reached an assertion verdict in this run. Freeze the denominator and coverage links with the run scope. Show “N/A” when no criteria were baselined. These measures track requirement traceability and exercise by the selected suite.
- **Exports.** Compute counts and persist the report snapshot before generating narrative. Render HTML and PDF from the same escaped data with controlled templates. A headless Chromium render can produce the PDF with print CSS. Keep the PDF renderer offline and restrict evidence links to separately authorized downloads. [Playwright PDF rendering](https://playwright.dev/python/docs/api/class-page#page-pdf)

## 6. Identity, browser isolation, and Jira approval

- **Identity and permissions.** Use an OpenID Connect identity provider for interactive sign-in and project-scoped application permissions for read, edit, review, run, integration configuration, and Jira creation. Map typical users to Viewer, QA Author, QA Reviewer, or Project Admin and enforce permissions on each resource in the service layer. Use authenticated Streamable HTTP and OAuth resource authorization for the remote MCP endpoint. Recheck caller scope and project access server-side before every tool operation. [OpenID Connect](https://openid.net/developers/how-connect-works/), [MCP Python SDK authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/)
- **Browser boundary.** Restrict functional runs to registered, authorized QA environments. Enforce runner network policy for navigation, redirects, and subresources. Restrict what the runner can reach from its container, use least-privilege fixture identities, and apply per-run deadlines, concurrency limits, and artifact size limits. Keep database, Jira, and model secrets out of the browser runner. [OWASP guidance on outbound request controls](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html)
- **Untrusted content and private evidence.** Treat imported cells, retrieved documents, Jira text, and recorded logs as data. Reject formula cells on import, escape user-supplied output, and keep model-generated text out of executable steps until reviewed and validated. Limit provider input to permitted, redacted excerpts. Restrict raw screenshots and traces to authorized project users, redact where feasible, and apply retention to artifacts and indexes. Configure credentials via environment variables backed by a deployment secret store. [OWASP prompt injection guidance](https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html)
- **MCP tools and Jira writes.** Expose operations for Jira issue retrieval, case reads, execution reads, and creating an approved bug. Validate identifiers, scope, and response size with Pydantic. Issue reads are mapped to allowed Jira projects. The creation tool receives the ID of a saved approved draft. Verify the caller, project, draft revision, approval expiry, and any prior submission before claiming that operation. Bind approval to the destination and exact payload the human reviewed. Use Jira Cloud REST v3 and discover the configured issue type and required fields. Map validation, permission, rate-limit, and upstream failures to actionable tool errors. If Jira may already have created an issue, record an uncertain outcome and reconcile before attempting another write. [MCP tool schemas](https://modelcontextprotocol.io/specification/latest/server/tools), [Jira Cloud issue operations](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/)
- **Logging and audit.** Write structured logs with request, job, run, and attempt IDs as applicable, timed stage transitions, and redacted errors. Record review decisions, run requests, environment changes, artifact access, and Jira actions in project audit events with actor and timestamp.

## 7. Worked design example

> CART-QTY-01. A shopper can save a whole-number line-item quantity from 1 through 5. Invalid values display “Enter a whole number from 1 to 5” and preserve the saved quantity.

Use a seeded account with a fresh cart, one line item saved at quantity 2, and five units available. A positive draft sets quantity to 3 and checks that it remains 3 after reload. Boundary drafts check 1 and 5. Negative drafts use 0, 6, and 2.5 and verify the error and persisted quantity 2. An edge scenario asks what happens when stock falls to zero after the cart loads. The requirement leaves that behavior open, so the system asks QA to clarify before generating an executable assertion for that scenario. These are proposed test inputs and expected results.

## 8. Incremental delivery plan

| Phase | Reviewable outcome |
| --- | --- |
| 2 | Schema and migrations plan, repository layout, permission matrix, REST contracts, error envelopes, and example payloads. |
| 3 | Authenticated case management with CSV/XLSX preview and import, revision history, and API unit and integration tests. |
| 4 | Chromium runner, seeded demo scenarios, durable run history, structured evidence, and deterministic summaries. |
| 5 | Validated LLM generation with ambiguity detection and an API-driven review workflow. |
| 6 | Versioned retrieval, persisted LangGraph workflows and evidence-grounded analysis, and HTML/PDF reports with optional AI narratives. |
| 7 | Authenticated MCP tools, Jira Cloud reads, and approval-gated bug creation with audit and reconciliation. |
| 8 | React dashboard for cases, reviews, executions, artifacts, reports, and Jira draft approvals. |
| 9 | Docker Compose, GitHub Actions, and full automated checks covering permissions, import rollback, worker interruption, citation scoping, report metrics, and duplicate Jira submissions. |
| 10 | GitHub-ready README, diagrams, runbook, setup and execution commands, environment configuration, sample data, and a verified demo walkthrough. |

Each phase ends with a validation checkpoint. Installation and execution commands first accompany the relevant implemented components. Coverage formulas, the demo target, the initial browser, the knowledge-base and import formats, and Jira Cloud are proposed defaults for this review.
