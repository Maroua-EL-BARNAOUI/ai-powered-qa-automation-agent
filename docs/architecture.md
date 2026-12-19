# System architecture

The application uses FastAPI and MCP as entry points into shared project services. React presents review and investigation workflows. Workers handle model calls, browser execution, indexing, report rendering, and outbound Jira requests. PostgreSQL records the lifecycle from requirement revision to execution evidence and report.

## Deployment boundaries

```mermaid
flowchart TB
    Operator["QA engineer"] --> Gateway["Nginx and React"]
    Gateway -->|"Same-origin REST"| API["FastAPI"]
    MCPClient["MCP client"] -->|"Scoped bearer token"| MCP["MCP HTTP server"]
    API -. "OIDC sign-in and token validation" .-> Identity["Identity provider"]
    MCP -. "MCP audience validation" .-> Identity

    API --> Services["Project services and validation"]
    MCP --> Services
    Services --> PG[("PostgreSQL")]
    Services -->|"Authorized downloads"| Files[("Evidence volume")]

    PG <-->|"Jobs, leases and results"| Generation["Generation worker"]
    PG <-->|"Approved runs and outcomes"| Execution["Execution worker"]
    PG <-->|"Findings, sources and reports"| Analysis["Analysis worker"]
    PG <-->|"Approved submissions"| JiraWorker["Jira worker"]

    Generation <--> Chroma[("ChromaDB")]
    Analysis <--> Chroma
    Generation -.-> Model["Configured model provider"]
    Analysis -.-> Model
    Execution --> Browser["Sandboxed Chromium"]
    Browser -->|"Registered loopback route"| Cart["Checkout demo"]
    Execution --> Files
    Analysis --> Files
    JiraWorker --> Jira["Mapped Jira Cloud project"]
    Services -. "Authorized lookup and reconciliation" .-> Jira
```

| Decision | Reason |
| --- | --- |
| Shared application services | REST and MCP enforce the same project membership, revision, and approval rules. Pydantic validates request bodies, tool arguments, browser bindings, and model output at the relevant boundary. |
| PostgreSQL as the authoritative store | Revisions, roles, audit events, idempotency records, checkpoints, and job claims need transactional consistency. A worker claims a job with a lease and rechecks ownership before storing results. |
| Dedicated workers | Browser runs, indexing, and provider calls can outlive a request. Worker processes have separate credentials and can fail without taking down the browser UI or API. |
| OIDC browser session | The server exchanges the authorization code with state, nonce, and PKCE, then stores a server-side session. Browser writes require a CSRF value. API and MCP bearer clients use their configured audiences. |
| Scoped vector retrieval | Chroma narrows the candidate context. PostgreSQL identifies active source revisions and provides the authoritative excerpts and citation records for the requested project. |
| Isolated browser execution | The worker sends validated actions to Chromium in a separate process. It uses an allowlisted loopback target and records the actual assertions and artifacts. |
| Browser/API on one origin | The container gateway serves compiled React and forwards REST traffic on the same origin. The Docker network keeps PostgreSQL and Chroma off published host ports. |
| Evidence volume and report snapshots | Browser artifacts and exports persist with metadata and checksums. A report captures the run and available findings at a specific cutoff so later edits can appear in a new report version. |

See the [deployment guide](phase-9-deployment.md) for startup order, container profiles, and production configuration. The original HTTP contracts and payload examples are in the [REST contracts](phase-2-api-contracts.md).

## Generation and human review

```mermaid
flowchart TD
    Start["Queue a requirement revision and feature"] --> Context["Retrieve project context"]
    Context --> Assess["Analyze requirement and criteria"]
    Assess --> Block{"Blocking question?"}
    Block -->|"Yes"| Pause["Persist questions and pause"]
    Pause -->|"Continue with revised requirement"| Context
    Pause -->|"Cancel"| Stop["Cancelled workflow"]
    Block -->|"No"| Draft["Generate and validate structured cases"]
    Draft --> Review["Store drafts and request human review"]
    Review -->|"Case revision approved"| Eligible["Approved case revision"]
    Review -->|"Rejected"| Rework["Case revision remains ineligible"]
```

The generation graph checkpoints the clarification interrupt so a reviewer can supply a newer requirement revision. The application validates proposed cases and source quotes before it stores drafts and creates review requests. Execution eligibility also requires an approved automation binding for the selected revision.

| Stage | Input | Output and transition |
| --- | --- | --- |
| Requirement analysis | Requirement revision, acceptance criteria, and retrieved excerpts | Structured questions and criterion links. A blocking question pauses the graph. When the author clarifies it, analysis runs on the supplied revision. |
| Test case generation | Current assessment, requirement text, permitted criterion IDs, and evidence excerpts | Validated test case drafts, source links, and pending review requests. Human decisions are recorded by the review service. |
| Test execution | Approved case and binding revisions, target configuration, and selected requirement criteria | Persisted results, timing, step outcomes, and captured artifacts. A completed run queues post-run processing. |
| Failure analysis | Failed or errored attempts, recorded evidence, and optional project excerpts | Tentative category, observable evidence identifiers, reasoning, and a next verification step. A reviewer can confirm or override the finding with a note. |
| Reporting | Run outcomes, selected criteria, critical failures, and available findings | Versioned summary, recommendations, and export jobs that produce HTML or PDF. |

See the [LangGraph definitions](../backend/src/qa_agent/workflows/graphs.py) and the [generation worker](../backend/src/qa_agent/application/generation_worker.py).

## From test execution to report

```mermaid
sequenceDiagram
    participant Q as QA reviewer
    participant A as FastAPI
    participant D as PostgreSQL
    participant W as Execution worker
    participant B as Playwright
    participant F as Analysis worker
    Q->>A: Queue approved case and binding
    A->>D: Freeze revisions and create run job
    W->>D: Claim the run and check the lease
    W->>B: Execute typed actions on the registered cart
    B-->>W: Return step results and captured evidence
    W->>D: Save outcomes and queue post-run work
    F->>D: Read attempts for the completed run
    opt Failed or errored attempts exist
        F->>D: Store evidence-linked findings
    end
    F->>D: Store the report snapshot
    Q->>A: Request HTML or PDF export
    F->>D: Record the completed export
    A-->>Q: Serve the authorized download
```

The post-run graph reads recorded attempts and routes through failure analysis when failed or errored attempts exist. With a model configured, automatic analysis can send up to three attempts per run to that model. A reviewer can also request a separate analysis once additional logs are available. Findings require valid evidence references, and model-suggested application or test-script diagnoses need supporting context or an application log. The deterministic baseline can leave the cause undetermined.

| Metric | Definition |
| --- | --- |
| Pass rate | Passed verdicts divided by passed plus failed verdicts |
| Failure rate | Failed verdicts divided by passed plus failed verdicts |
| Requirements coverage | Selected criteria linked to the latest approved revisions of active project cases at queue time, divided by the number of criteria in scope |
| Exercised coverage | Criteria linked to a case with a passed or failed verdict, divided by the number of criteria in scope |
| Critical failures | Critical-priority items with a failed or errored outcome |

Rates with no eligible denominator are unavailable. Counts retain errored, skipped, cancelled, incomplete, and pending outcomes separately. See the [execution service](../backend/src/qa_agent/application/execution.py), [coverage service](../backend/src/qa_agent/application/coverage.py), and [analysis worker](../backend/src/qa_agent/application/analysis_worker.py).

## Jira approval boundary

```mermaid
flowchart LR
    Attempt["Failed attempt"] --> Draft["Versioned Jira draft"]
    Draft --> Reviewer{"Human review"}
    Reviewer -->|"Approved revision"| Request["REST or MCP submission"]
    Reviewer -->|"Rejected"| Edit["Revise and request a new review"]
    Request --> Worker["Worker rechecks scope, approval and payload"]
    Worker --> Destination["Mapped Jira Cloud project"]
    Destination -->|"Confirmed"| Result["Store issue key and URL"]
    Destination -->|"Outcome uncertain"| Reconcile["Reconcile by correlation label"]
```

MCP issues and execution tools take validated project identifiers. Jira creation accepts the exact approved draft revision and records an idempotent submission. Approval is time-limited, and a change to the draft or its destination requires a fresh approval. When Jira may have received a request without confirming it, the worker records the uncertainty for reconciliation. See the [MCP and Jira guide](phase-7-mcp-jira.md).

## Design records

The phase notes preserve the original decisions and detailed contracts. Use the [initial architecture proposal](phase-1-architecture.md) and the [data model](phase-2-data-and-layout.md) when tracing how the pilot evolved.
