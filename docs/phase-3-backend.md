# Phase 3 · Backend and test case management

The first backend release implements PostgreSQL migrations, OIDC access-token authentication, project memberships and roles, feature and suite catalogs, versioned test cases, reviewer decisions, and CSV/XLSX preview and commit. It also includes paginated REST reads, structured logs, standard error bodies, and an audit trail.

## Run locally

Use Python 3.12 or later, a PostgreSQL database, and an OpenID Connect provider that issues RS256 access tokens for a dedicated API audience. Configure the exact issuer, trusted JWKS URL, audience, and subject of the user allowed to create the first project. The API uses bearer authentication in this phase. Browser sign-in and session handling are planned alongside the React dashboard.

Run these commands in PowerShell 7 from the repository root.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e "./backend[test]"
Copy-Item .env.example .env
~~~

Edit the local .env using the database credentials and identity settings for your deployment. PostgreSQL must have the destination database ready before Alembic runs. Export QA_DATABASE_URL for Alembic, which reads the environment directly. URL-encode credentials when assembling a PostgreSQL URL. In PowerShell the following prompt suppresses display of the URL.

~~~powershell
$env:QA_DATABASE_URL = Read-Host 'PostgreSQL database URL' -MaskInput
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m uvicorn qa_agent.api.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
~~~

The interactive API is under /docs, OpenAPI under /openapi.json, and readiness under /health/ready. Use a short-lived API access token from your identity provider. The token's issuer and audience must match configuration. A user's account record is created when they first call /api/v1/me with a valid token.

## Preview and import the sample suite

Open a second PowerShell session at the repository root. The API inserts no test case revisions until the preview is committed.

~~~powershell
$qaUrl = 'http://127.0.0.1:8000/api/v1'
$qaApiToken = Read-Host 'Short-lived API access token' -MaskInput
$qaHeaders = @{ Authorization = "Bearer $qaApiToken" }
$qaProject = Invoke-RestMethod -Method Post -Uri "$qaUrl/projects" -Headers $qaHeaders `
  -ContentType 'application/json' -Body '{"slug":"checkout-demo","name":"Checkout Demo"}'
$qaScope = "$qaUrl/projects/$($qaProject.id)"
Invoke-RestMethod -Method Post -Uri "$qaScope/features" -Headers $qaHeaders `
  -ContentType 'application/json' -Body '{"key":"CART","name":"Shopping Cart"}'
Invoke-RestMethod -Method Post -Uri "$qaScope/suites" -Headers $qaHeaders `
  -ContentType 'application/json' -Body '{"key":"REGRESSION","name":"Regression"}'
$qaUpload = Invoke-RestMethod -Method Post -Uri "$qaScope/import-batches" -Headers $qaHeaders `
  -Form @{ file = Get-Item .\examples\cart-import.csv }
Invoke-RestMethod -Uri "$qaScope/import-batches/$($qaUpload.id)/rows" -Headers $qaHeaders
$qaCommitHeaders = $qaHeaders + @{ 'Idempotency-Key' = [guid]::NewGuid().ToString() }
Invoke-RestMethod -Method Post -Uri "$qaScope/import-batches/$($qaUpload.id)/commit" -Headers $qaCommitHeaders
Invoke-RestMethod -Uri "$qaScope/cases" -Headers $qaHeaders
~~~

Request review by posting the case's latest revision ID to the project reviews collection. Read the review to get its ETag and send that value in If-Match when a QA Reviewer or Project Admin approves or rejects it. The case summary retains the latest and latest approved revision IDs independently. Assign a second user the reviewer role to exercise the handoff.

CSV accepts UTF-8 with an optional BOM. XLSX uses its first worksheet and the same header. Keep multiline CSV steps inside one quoted field. Uploads accept up to 5 MiB and 1,000 data rows, with additional bounds for decompressed Excel content and request bodies. Formula cells surface as row errors. The preview shows valid proposed revisions and their action. Commit checks the same project, owner, preview lifetime, and target versions in one transaction. A stale row rolls back the whole batch.

## Test and inspect

~~~powershell
$env:QA_TEST_DATABASE_URL = Read-Host 'Disposable PostgreSQL test database URL' -MaskInput
.\.venv\Scripts\python.exe -m pytest backend/tests -q
.\.venv\Scripts\ruff.exe check backend
~~~

Database tests require permissions to create and drop their own schemas. They apply real migrations to randomly named schemas and remove those schemas after each test. Without QA_TEST_DATABASE_URL, database tests are skipped and parser tests still run. Authentication tests exercise real JWT signatures with test-generated RSA keys and a local JWKS substitute. For deployment, the verifier loads keys from the configured provider. [PyJWT verification and JWKS](https://pyjwt.readthedocs.io/en/stable/usage.html)

Mutations in a project take a short row lock on the project to serialize permission-sensitive changes, reviews, and import commits. Import parsing happens before that lock. Reassess the lock granularity when measuring write contention. The repository implements project-scoped authorization in application services and scoped foreign keys in PostgreSQL. Keep identity and database credentials in environment variables, keep the API behind TLS outside loopback, and configure capacity and rate limits at the deployment ingress. Preview retention cleanup and wider OIDC provider interoperability are future deployment work.

The [Phase 2 API contract](phase-2-api-contracts.md) covers the planned additions. The running OpenAPI document reflects the routes available in this release.
