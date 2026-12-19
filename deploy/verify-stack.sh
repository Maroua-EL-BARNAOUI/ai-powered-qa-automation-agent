#!/usr/bin/env bash
set -euo pipefail

compose=(docker compose "$@")
origin="${QA_WEB_ORIGIN:-http://127.0.0.1:8080}"
resource="${QA_MCP_RESOURCE_URL:-http://127.0.0.1:8081/mcp}"

dashboard=$(curl --fail --silent --show-error --max-time 10 "$origin/")
grep -Fq '<title>QA Automation Workspace</title>' <<<"$dashboard"
curl --fail --silent --show-error --max-time 10 "$origin/health/ready" >/dev/null
session=$(curl --fail --silent --show-error --max-time 10 "$origin/api/v1/session")
grep -Fq '"authenticated":false' <<<"$session"
echo "Dashboard, API readiness, and anonymous session verified."

"${compose[@]}" exec -T api python - <<'PY'
from sqlalchemy import create_engine, text

from qa_agent.config import Settings

engine = create_engine(Settings().database_url.get_secret_value())
with engine.connect() as database:
    migrated, restricted_role = database.execute(text(
        "SELECT to_regclass('public.browser_sessions') IS NOT NULL, NOT rolsuper "
        "FROM pg_roles WHERE rolname = current_user"
    )).one()
assert migrated and restricted_role
print("PostgreSQL migrations and non-superuser application role verified.")
PY

"${compose[@]}" exec -T execution python - <<'PY'
from os import getuid

from playwright.sync_api import expect, sync_playwright

from qa_agent.config import Settings

assert getuid() != 0
with sync_playwright() as playwright:
    browser = playwright.chromium.launch(chromium_sandbox=True, timeout=15_000)
    try:
        page = browser.new_page()
        response = page.goto(Settings().demo_origin + "/cart", timeout=10_000)
        assert response is not None and response.ok
        expect(page.get_by_test_id("line-quantity")).to_have_value("2")
    finally:
        browser.close()
print("Sandboxed Chromium can reach the loopback cart.")
PY

"${compose[@]}" exec -T analysis python - <<'PY'
from tempfile import TemporaryFile
from urllib.request import urlopen

from qa_agent.config import Settings
from qa_agent.execution.report_rendering import render_pdf

settings = Settings()
index_url = str(settings.chroma_url).rstrip("/")
with urlopen(f"{index_url}/api/v2/heartbeat", timeout=10) as response:
    assert response.status == 200

pdf = render_pdf("<html><body><h1>QA report smoke test</h1></body></html>")
assert pdf.startswith(b"%PDF") and len(pdf) > 1000
with TemporaryFile(dir=settings.artifact_dir) as evidence:
    evidence.write(pdf)
    evidence.seek(0)
    assert evidence.read(4) == b"%PDF"
print("Chroma heartbeat, offline PDF rendering, and evidence volume verified.")
PY

if "${compose[@]}" ps --status running --services | grep -Fxq mcp; then
    metadata="${resource%/mcp}/.well-known/oauth-protected-resource/mcp"
    body=$(curl --fail --silent --show-error --max-time 10 "$metadata")
    grep -Fq "\"resource\":\"$resource\"" <<<"$body"
    status=$(curl --silent --show-error --max-time 10 --output /dev/null --write-out '%{http_code}' \
        --request POST --header 'Content-Type: application/json' \
        --data '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' "$resource")
    test "$status" = 401
    echo "MCP protected resource metadata and anonymous denial verified."
fi
