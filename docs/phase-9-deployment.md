# Phase 9 · Docker deployment and GitHub Actions

## Start the stack

Use Docker Desktop in Linux container mode or Docker Engine with the Compose plugin. Create .env.compose from the example and protect it as a credentials file. Generate a different hexadecimal password for each of QA_POSTGRES_ADMIN_PASSWORD and QA_POSTGRES_PASSWORD. Hexadecimal values can be inserted into the database URL without escaping.

```powershell
Copy-Item .env.compose.example .env.compose
# Run once per password and copy each value into .env.compose.
[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLowerInvariant()
```

```bash
cp .env.compose.example .env.compose
# Run once per password and copy each value into .env.compose.
openssl rand -hex 24
```

For browser sign-in, configure the issuer, JWKS URL, API audience, and client ID in .env.compose. Set QA_OIDC_OPERATOR_SUBJECTS to a JSON array of approved provider subjects. At the default port, register http://127.0.0.1:8080/api/v1/session/callback with the identity provider. If you change QA_WEB_PORT, update QA_WEB_ORIGIN and register the new callback. See the [dashboard sign-in guide](phase-8-dashboard.md).

```bash
docker compose --env-file .env.compose config --quiet
docker compose --env-file .env.compose up -d --build --wait --wait-timeout 150
docker compose --env-file .env.compose ps
```

Open http://127.0.0.1:8080. The dashboard and API use a shared origin. The public readiness route is /health/ready. With the example identity settings, readiness and anonymous session checks work locally. A registered identity provider is required to sign in.

## Services and persistence

| Service | Responsibility |
| --- | --- |
| Dashboard and API | Nginx serves React and forwards API requests. FastAPI checks identity and project permissions. |
| PostgreSQL and migration | PostgreSQL initializes an application role without superuser access. A one-shot process applies Alembic migrations before the API and workers start. |
| Cart and execution | The owned demo cart binds to loopback in a network namespace shared with the execution worker. Chromium launches under a dedicated non-root user with its sandbox enabled. |
| Chroma and analysis | Chroma stores document embeddings on the internal network. The analysis worker processes source indexing, observed failures, reports, and exports. |
| Optional generation, Jira, and MCP | Compose profiles enable the worker or external interface when its provider settings are configured. |

The database, index, and evidence use named volumes. The API mounts evidence read-only and workers mount it for writing. PostgreSQL credentials are applied only during initialization. Use database administration procedures to rotate an existing volume's credentials. Compose startup checks the database and migrations before the application starts. [Compose startup order](https://docs.docker.com/compose/how-tos/startup-order/)

The execution worker's internal network provides PostgreSQL connectivity and the registered local cart. Browser workers use Playwright's published seccomp profile and 512 MiB of container-private shared memory. The profile permits the user namespaces Chromium needs to sandbox. The browser workers add SYS_CHROOT back after dropping Docker's default capabilities because the published profile uses it to allow Chromium's namespace chroot. If the browser launch fails, verify that the host kernel supports unprivileged user namespaces in containers. [Playwright container guidance](https://playwright.dev/python/docs/docker#crawling-and-scraping)

### Optional profiles

```bash
docker compose --env-file .env.compose --profile generation --profile mcp --profile jira up -d --build --wait
```

Enable only the profiles you use. Set QA_LLM_API_KEY and QA_LLM_MODEL for generation. Set QA_EMBEDDING_MODEL together with the provider key to select external embeddings. With the default embedding implementation, keep the same configuration across workers. The Jira worker needs QA_JIRA_SITES and an approved project mapping. MCP uses a separate token audience and, by default, binds to http://127.0.0.1:8081/mcp. See the [generation guide](phase-5-test-generation.md) and [MCP and Jira guide](phase-7-mcp-jira.md).

The Compose ports are loopback-only. For a shared deployment, put a TLS reverse proxy in front, configure public HTTPS origins and audiences, and provide managed secrets and durable backups for the volumes. The execution target remains the included cart demo.

## Automated verification

With the default Compose stack running and Bash available, run the same smoke test as the workflow. Export QA_WEB_ORIGIN or QA_MCP_RESOURCE_URL first if you changed either published URL.

```bash
bash deploy/verify-stack.sh --env-file .env.compose
```

The check verifies the dashboard and API through Nginx, the migrated database and restricted role, sandboxed Chromium against the cart, Chroma connectivity, and offline PDF rendering. If MCP is running, it also checks protected-resource metadata and anonymous access denial.

```bash
cd backend
uv sync --locked --extra test
uv run --no-sync playwright install chromium
# Set QA_TEST_DATABASE_URL to an isolated PostgreSQL database that permits test schemas.
uv run --no-sync pytest -q -ra
```

GitHub Actions runs Python linting and Alembic checks, unit and integration tests with real PostgreSQL, the locked React build, and container smoke checks. Integration tests use locally controlled identities and fixtures for external providers. The workflow requires no repository service credentials. [GitHub Actions PostgreSQL service containers](https://docs.github.com/en/actions/tutorials/use-containerized-services/create-postgresql-service-containers)

## Versioned delivery

Pushing a version tag such as v1.0.0 runs the full validation workflow before publishing the backend, browser worker, and dashboard images for linux/amd64 to GitHub Container Registry under the repository's package path. Set QA_BACKEND_IMAGE, QA_BROWSER_IMAGE, and QA_DASHBOARD_IMAGE to the versioned registry references in the deployment environment. Then run the following commands using a registry identity with package read access when required.

```bash
docker compose --env-file .env.compose pull
docker compose --env-file .env.compose up -d --no-build --wait --wait-timeout 150
```

Image publishing does not deploy to a remote server. The registry workflow requires package write access and runs only on version tags.
