# Phase 8 · React dashboard

The dashboard uses React, TypeScript, and Vite. Each screen calls the same FastAPI endpoints as other clients. PostgreSQL remains the source of truth for project membership, revision approvals, outcomes, and report status. Background work stays in the execution, generation, and analysis workers so users can leave the page and return to the results.

## Start locally

Set up Python, PostgreSQL, and an OpenID Connect provider using the [backend walkthrough](phase-3-backend.md). Use Node.js 22.12 or later for the dashboard. Register a client for Authorization Code with PKCE (S256) and the exact callback http://127.0.0.1:5173/api/v1/session/callback with your identity provider.

Add these settings to your local .env file.

```dotenv
QA_WEB_ORIGIN=http://127.0.0.1:5173
QA_WEB_OIDC_CLIENT_ID=your-registered-client-id
QA_WEB_OIDC_AUDIENCE_PARAMETER=resource
```

Choose resource for providers that accept OAuth resource indicators, audience when the provider uses that parameter, or none when the client already receives the configured API audience. The provider must deliver an RS256 ID token for the browser client and an RS256 JWT access token for QA_OIDC_AUDIENCE. For a confidential client using client_secret_basic, set QA_WEB_OIDC_CLIENT_SECRET in the backend environment.

Start the API from the repository root.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend/alembic.ini upgrade head
.\.venv\Scripts\python.exe -m uvicorn qa_agent.api.main:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

Start the dashboard in another terminal.

```powershell
cd frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5173 and sign in. Vite forwards /api to the local API so requests use one browser origin. Set the QA_VITE_API_TARGET process variable if your API is on a different port. npm run build emits the static site to frontend/dist. A deployment should serve that site and proxy /api under the same HTTPS origin. [Vite server proxy documentation](https://vite.dev/config/server-options.html#server-proxy)

## Walk through a real run

1. Sign in as a configured instance operator and create a project. An operator can use the administration API to assign project roles.
2. Under **Test cases**, create the CART feature and import [cart-import.csv](../examples/cart-import.csv). Review the validation preview before committing the import.
3. Open a case, request review of its current revision, inspect the target in **Reviews**, and approve it with an authorized account. Add a typed automation binding for the cart demo and approve the binding separately.
4. Start the demo target and Chromium worker using the [execution guide](phase-4-browser-execution.md). Create a demo environment under **Test runs**, queue a run, and open a recorded attempt to inspect steps, browser logs, screenshots, and traces.
5. Use **Reports** to export a completed run, and **Knowledge base** to add project sources. Start the workers and configure retrieval as described in the [knowledge and reporting guide](phase-6-knowledge-workflows.md).
6. Use **Jira** to inspect an issue or prepare a bug draft. The project administrator configures Jira, a reviewer approves the exact draft revision, and an authorized submitter confirms sending it. See the [Jira setup guide](phase-7-mcp-jira.md).

## Architecture and operating limits

- Browser sign-in uses the authorization code flow with state, nonce, and PKCE. FastAPI keeps the opaque session in PostgreSQL and issues an HttpOnly, SameSite cookie. Outside loopback, configure HTTPS for secure cookies. JavaScript receives a CSRF value from the session endpoint and sends it on write requests. The API checks the configured origin and current membership. [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html#CodeFlowAuth)
- The UI exposes the worker's queued, running, and terminal states. Metrics and citations come from persisted results. Reports and analyses may be unavailable until their worker completes the associated job.
- This deployment runs the included, registered loopback cart target. A live model, vector index, Jira Cloud, and a production identity provider require separate configuration. Project membership is managed through the administration API.
- Keep callback query strings out of access logs. The authorization code is sent only to the provider's token endpoint, and provider tokens stay on the backend.
