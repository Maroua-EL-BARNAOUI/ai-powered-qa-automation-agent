# Phase 2 · Data model and repository design

**Status** — Proposed for review. The [Phase 1 proposal](phase-1-architecture.md) defines the intended behavior. The [API and MCP contracts](phase-2-api-contracts.md) define how clients interact with this design.

## 1. Repository layout

The following is the target structure. Each development phase adds the directories and files it uses.

~~~text
ai-powered-qa-automation-agent/
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── migrations/
│   ├── src/qa_agent/
│   │   ├── api/               # FastAPI routers, dependencies, HTTP mapping
│   │   ├── domain/            # Domain values, state transitions, policies
│   │   ├── application/       # Use cases and interfaces for external adapters
│   │   ├── persistence/       # SQLAlchemy models, repositories, transactions
│   │   ├── workflows/         # LangGraph definitions and node adapters
│   │   ├── execution/         # Worker dispatch and Playwright runner entry point
│   │   ├── knowledge/         # Source parsing, indexing, and scoped retrieval
│   │   ├── reporting/         # Metrics and HTML/PDF templates
│   │   ├── integrations/      # Identity, Jira, model, and private storage adapters
│   │   └── mcp/               # MCP registration and error mapping
│   └── tests/
│       ├── unit/
│       └── integration/
├── frontend/                  # React and TypeScript dashboard
├── examples/                  # Owned demo target and synthetic seed data
├── docs/
├── .github/workflows/
├── .env.example
├── compose.yaml
└── README.md
~~~

Domain rules depend on domain values. Application services own transaction boundaries and call repository and integration interfaces. REST, MCP, and LangGraph invoke those same services, which centralizes project membership, approvals, and error semantics. Persistence mappings and Pydantic wire models stay outside the domain so database or client changes can evolve independently. The runner ships as a distinct entry point with narrowly scoped inputs and no database, Jira, or model credentials.

Use SQLAlchemy 2 with a PostgreSQL driver for database access and Alembic for reviewed migrations. A migration is applied by a deployment task before the application starts. Pydantic validates interface data and bounds JSON fields before persistence. [Alembic migration tutorial](https://alembic.sqlalchemy.org/en/latest/tutorial.html)

## 2. Relational conventions

- Use UUID primary keys, UTC timestamps stored as timestamptz, and integer revision numbers beginning at 1. Project-scoped tables carry project_id. Each referenced scoped table has a unique (project_id, id) key so composite foreign keys can prevent cross-project references. Back the public case key with a unique (project_id, key) constraint.
- Unless marked optional, the business fields listed below are required. Use typed columns and foreign keys for identities, revisions, ownership, filters, and state. Use bounded JSONB for flexible documents such as a validated typed step's arguments or a frozen report summary. Validate state values with named check constraints. Require correct state transitions in transaction-scoped services.
- Freeze the content of each submitted revision. Resolve a stable human key to its version history. Archive identities where history must remain readable. Keep restrictive deletion rules for approved versions and run evidence metadata. Apply retention through explicit jobs that can purge blobs and leave metadata recording why an artifact is unavailable.
- Use project scope in every repository operation, including lookups by UUID. Service authorization evaluates project membership and required permission. Foreign keys provide a separate safeguard for relations stored in PostgreSQL. [PostgreSQL constraints](https://www.postgresql.org/docs/current/ddl-constraints.html)

## 3. Tables and relationships

Common fields such as project_id, primary key, and creation timestamp are omitted from the table descriptions.

~~~mermaid
erDiagram
    PROJECT ||--o{ TEST_CASE : contains
    TEST_CASE ||--|{ TEST_CASE_REVISION : versions
    TEST_CASE_REVISION ||--o{ AUTOMATION_BINDING : implements
    TEST_CASE_REVISION ||--o{ CRITERION_CASE_LINK : covers
    ACCEPTANCE_CRITERION ||--o{ CRITERION_CASE_LINK : maps
    RUN ||--|{ RUN_ITEM : freezes
    TEST_CASE_REVISION ||--o{ RUN_ITEM : selected_for
    AUTOMATION_BINDING ||--o{ RUN_ITEM : used_by
    RUN_ITEM ||--o{ ATTEMPT : records
    ATTEMPT ||--o{ FAILURE_ANALYSIS : supports
    RUN ||--o{ REPORT : summarizes
~~~

### Identity, planning, and import

| Table | Principal columns and constraints |
| --- | --- |
| **users** | oidc_issuer, oidc_subject, display_name, optional disabled_at. Unique on issuer and subject. |
| **projects** | slug, name, optional archived_at. Unique slug. |
| **project_members** | project_id, user_id, role. Unique (project_id, user_id). Revocation removes active membership and writes an audit event. |
| **features** / **suites** | Each has key, name, optional archived_at. Keys are unique per project within each table. A suite can span features. |
| **requirements** / **requirement_revisions** | Stable requirement key plus immutable revision with body, creator, and revision_number. Unique (requirement_id, revision_number). Explicitly select requirement revisions when creating a run. |
| **acceptance_criteria** | requirement_revision_id, criterion_key, description. Unique (requirement_revision_id, criterion_key). A criterion belongs to exactly one requirement revision. |
| **test_cases** / **test_case_revisions** | Stable case key, optional archive timestamp, and immutable revisions. Each revision carries feature_id, description, preconditions, expected_result, priority, category, author_id, origin, and optional generation_workflow_id. Unique (case_id, revision_number). Origin is manual, import, or generated. |
| **test_steps** / **suite_cases** | Steps carry case_revision_id, positive position, instruction, and optional step expectation. Unique (case_revision_id, position). Suite membership links stable case IDs with a unique (suite_id, case_id) pair. |
| **criterion_case_links** | Maps criterion_id to case_revision_id. Unique pair. Scope and links can be snapshotted for reporting. |
| **import_batches** / **import_rows** | Batch has owner_id, file_name, checksum, state, expires_at, and optional committed_at. Each row records a positive source row number, validated draft or errors, and the observed latest case revision when proposing an update. Unique (batch_id, row_number). |

### Review, automation, and run records

| Table | Principal columns and constraints |
| --- | --- |
| **automation_bindings** | case_revision_id, binding_version, creator_id, and typed step snapshot with schema version. Unique (case_revision_id, binding_version). Bindings rely on runtime validation of action names, argument shapes, and fixture aliases. |
| **reviews** | Exactly one target FK among case_revision_id, automation_binding_id, jira_draft_revision_id, and analysis_id. Carries requested_by, state, optional decided_by, optional decided_at, optional rationale, and optional expires_at. One review per immutable target. Approval of a changed payload requires a new revision. |
| **environments** / **environment_revisions** | Stable environment slug with scheduler enablement. Each version freezes a configured target, approved network policy identifier, browser, and fixture configuration references. Unique (environment_id, revision_number). Restrict actual destinations to admin-registered QA targets and enforce the policy in the runner at dispatch. |
| **runs** | requested_by, environment_revision_id, state, queued_at, optional started_at, optional finished_at, and optional cancellation_requested_at. |
| **run_items** | run_id, case_id, case_revision_id, binding_id, case priority snapshot, optional terminal disposition and reason. Unique (run_id, case_id). Composite FKs enforce that the revision belongs to the case and the binding belongs to the revision. |
| **run_coverage_baseline** / **run_item_criteria** | Snapshot of every in-scope criterion at submission with its design_covered flag. An exercised-coverage join maps run items to baseline criteria. Both joins include run_id, so a reference from one run cannot point into another. |
| **attempts** / **step_results** | Attempts carry run_item_id, positive attempt_number, status, start time, optional end time, duration_ms, and safe error fields. Steps carry attempt_id, step position, status, observed value or failure detail, and duration_ms. Unique (run_item_id, attempt_number) and (attempt_id, position). Durations are nonnegative. |
| **artifacts** | kind, private storage key, media_type, byte_size, checksum, created_at, optional expiration and purge data. Exactly one owner FK to attempt_id or report_export_id. The API serves authorized downloads using artifact IDs. |

### Jobs, retrieval, reporting, and Jira

| Table | Principal columns and constraints |
| --- | --- |
| **jobs** | kind, typed payload version and resource reference, state, not_before, optional lease_owner and lease_expires_at, positive lease_generation once claimed, attempt_count, and dedupe_key unique per project and job kind. |
| **idempotency_records** | user_id, operation, key, canonical request hash, resource reference, response status and safe response, expires_at. Unique (project_id, user_id, operation, key). |
| **workflow_instances** | kind, initiating_user_id, thread_id unique, status, optional requirement_revision_id or run_id, pause_reason, and optional terminal error code. LangGraph's checkpoint tables live in an infrastructure schema managed by its PostgreSQL checkpointer. |
| **knowledge_sources** / **knowledge_revisions** | Configured document policy, display name, source kind, optional active_revision_id and retirement timestamp. Each revision has source_id, revision_number, content hash, controlled content reference, parser/embedding versions, index state, and provenance for platform-owned sources. Unique (source_id, revision_number). Promote the active pointer only after indexing succeeds and only if a newer revision has not already been promoted. |
| **knowledge_chunks** / **citations** | Chunk belongs to a source revision and stores ordinal, anchor, content hash, and Chroma ID. Unique (source_revision_id, ordinal). Citation points to the exact chunk and exactly one parent generation artifact (a requirement-analysis output or case revision) or failure analysis. |
| **requirement_analyses** | workflow_id, requirement_revision_id, structured questions and gaps, and outcome. Keep each output when a requirement is clarified. |
| **failure_analyses** / **analysis_evidence** | Analysis references attempt_id, category, rationale, verification action, and version. Links reference step results, artifact excerpts, or attempt-level facts from the same attempt. Review state comes from reviews. Undetermined analyses may cite the recorded result and specify what evidence is missing. |
| **reports** / **report_exports** | A report version references run_id, cutoff, algorithm_version, immutable metric snapshot, and optional narrative with analysis references. Unique (run_id, revision_number). Exports have format and state, unique (report_id, format). The artifact FK links the generated files. |
| **jira_connections** | Project-approved Jira site or cloud identifier, project key, issue type mapping, and credential reference. Store a secret reference only. Keep active configuration versioned so a draft's authorized destination can be compared to current policy. |
| **jira_drafts** / **jira_draft_revisions** | Draft references attempt_id. Each revision stores a destination snapshot, editable safe payload, payload hash, and author. Unique (draft_id, revision_number). |
| **jira_submissions** | Unique draft_revision_id, approval_id, Jira correlation ID, state, optional external issue key, optional safe failure code, and timestamps. A single submission record tracks the full external-write lifecycle. |
| **audit_events** | actor reference, action, resource type and ID, redacted metadata, correlation_id, and occurred_at. Service identities mark background actions. Append events in the same transaction as the protected domain action when practical. |

## 4. State and transaction rules

- **Review and import.** Cases and bindings become selectable when their exact revisions have an approved review and their stable case remains active. Drafts are editable through new versions. Preview imports persist validated row snapshots and never apply a partial batch. On commit, lock affected cases in a stable order, verify revisions and file ownership, insert case revisions and audit entries in one transaction, and reject a stale preview as a conflict. A unique key resolves concurrent creates of the same new test ID.
- **Run submission.** Resolve suite membership and check the latest approved case revision and that revision's latest approved binding in one transaction. Explicit selections must name both revisions. Authorize the run and scope, freeze selections and requirement coverage, and commit the run and queued job together. Recheck environment enablement and policy immediately before dispatch. A disabled or changed environment prevents dispatch and surfaces a recorded reason.
- **Worker recovery.** Use ordered claims with PostgreSQL row locking and SKIP LOCKED. Claim in a short transaction, renew a lease while working, and require the current lease generation for state writes. Recover jobs that can safely be repeated. Mark interrupted browser attempts incomplete when progress or side effects are uncertain. Require a newly authorized run and reset fixtures for another attempt in that case. A cancellation request stops further dispatch and preserves outcomes already recorded. [PostgreSQL locking clause](https://www.postgresql.org/docs/current/sql-select.html)
- **Coverage.** Snapshot the design-covered flag for each baselined criterion based on project-wide approved, active case revisions at submission. Exercised coverage uses only links to selected case revisions that produced a pass or failure by the report cutoff. This lets a small suite report how much of the agreed scope it actually exercised.
- **Jira.** Claim a single approved draft revision in PostgreSQL and enqueue submission in the same transaction. Recheck approval, actor scope, exact payload hash, and destination policy before dispatch. A successful write stores the returned issue key. If the outcome is uncertain, keep the claim and reconcile using the correlation ID where supported or a human resolution. Repeated MCP or REST requests return the existing submission. A terminal rejection requires an updated draft and approval before another create operation.
- **Retrieval.** The default pilot visibility is project-wide for approved indexed sources. Keep source status, current revision, and authorization in PostgreSQL. Chroma holds a rebuildable index. The reader validates current revision and source eligibility after retrieval before exposing document text. Restricted raw execution artifacts are retrieved directly through their authorized metadata.

## 5. Migrations and validation

Apply migrations in dependency order and keep each migration versioned with its feature. Phase 3 introduces users, projects, memberships, feature/suite, case versions, reviews, import batches, idempotency, and audit records. Later migrations introduce automation and runs, generation and its requirement records, retrieval and reporting, and finally Jira. A single-target review constraint expands as target tables are introduced. Start with indexes for project-scoped case pagination and filters, latest case revisions, pending review queues, job eligibility and lease expiry, attempt order, artifact ownership, and audit/event history. Verify representative query plans as data volumes grow.

Phase 3 acceptance checks cover project isolation, stale writes, import rollback, duplicate keys, and immutable approved revisions. Later phases add worker-lease recovery, frozen report inputs, scoped citation retrieval, and Jira duplicate prevention. Integration tests apply the current migrations to a fresh PostgreSQL instance and use distinct QA author and reviewer fixtures.
