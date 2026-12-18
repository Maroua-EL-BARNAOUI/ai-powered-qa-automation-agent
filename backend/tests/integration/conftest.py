import importlib.util
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from qa_agent.api.main import create_app
from qa_agent.config import Settings
from qa_agent.execution.worker import Worker
from qa_agent.integrations.identity import OidcVerifier
from qa_agent.workflows.checkpoints import checkpoint_schema_name


@pytest.fixture
def postgres_url(monkeypatch):
    raw = os.environ.get("QA_TEST_DATABASE_URL")
    if not raw:
        pytest.skip("Set QA_TEST_DATABASE_URL to a PostgreSQL database that permits test schemas")
    url = make_url(raw)
    if url.get_backend_name() != "postgresql":
        pytest.fail("Integration tests require PostgreSQL")
    schema = f"qa_test_{uuid4().hex}"
    scoped_url = url.update_query_dict({"options": f"-csearch_path={schema}"})
    engine = create_engine(url)
    with engine.begin() as connection:
        connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
    try:
        rendered = scoped_url.render_as_string(hide_password=False)
        monkeypatch.setenv("QA_DATABASE_URL", rendered)
        backend = Path(__file__).resolve().parents[2]
        config = Config(str(backend / "alembic.ini"))
        command.upgrade(config, "head")
        yield rendered
    finally:
        with engine.begin() as connection:
            connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
            graph_schema = checkpoint_schema_name(schema)
            connection.exec_driver_sql(f'DROP SCHEMA IF EXISTS "{graph_schema}" CASCADE')
        engine.dispose()


@pytest.fixture
def api(postgres_url, monkeypatch):
    settings = Settings(
        database_url=postgres_url,
        oidc_issuer="https://issuer.example.test",
        oidc_audience="qa-api",
        oidc_jwks_url="https://issuer.example.test/keys",
        oidc_operator_subjects={"operator"},
    )
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    verifier = OidcVerifier(settings)
    monkeypatch.setattr(
        verifier.keys,
        "get_signing_key_from_jwt",
        lambda _: SimpleNamespace(key=private_key.public_key()),
    )

    def auth(subject, **overrides):
        claims = {
            "iss": settings.oidc_issuer,
            "aud": settings.oidc_audience,
            "sub": subject,
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        }
        claims.update(overrides)
        value = jwt.encode(claims, private_key, algorithm="RS256", headers={"kid": "qa-fixture"})
        return {"Authorization": f"Bearer {value}"}

    with TestClient(create_app(settings, verifier)) as client:
        yield client, auth


@pytest.fixture
def project(api):
    client, auth = api
    admin = auth("operator")
    created = client.post(
        "/api/v1/projects", headers=admin, json={"slug": "checkout", "name": "Checkout"}
    )
    assert created.status_code == 201, created.text
    prefix = created.headers["Location"]
    feature = client.post(f"{prefix}/features", headers=admin, json={"key": "CART", "name": "Cart"})
    suite = client.post(
        f"{prefix}/suites", headers=admin, json={"key": "REGRESSION", "name": "Regression"}
    )
    assert feature.status_code == suite.status_code == 201
    roles = {"author": "qa_author", "reviewer": "qa_reviewer", "viewer": "viewer"}
    for subject, role in roles.items():
        identity = client.get("/api/v1/me", headers=auth(subject))
        assert identity.status_code == 200
        who = identity.json()["id"]
        added = client.put(f"{prefix}/members/{who}", headers=admin, json={"role": role})
        assert added.status_code == 201, added.text
    return prefix, feature.json()["id"], suite.json()["id"]


@pytest.fixture
def demo(api, tmp_path):
    client, _ = api
    source = Path(__file__).resolve().parents[3] / "examples" / "cart_demo.py"
    spec = importlib.util.spec_from_file_location("local_qa_demo", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    with module.ThreadingHTTPServer(("127.0.0.1", 0), module.DemoHandler) as server:
        settings = client.app.state.settings
        settings.demo_port = server.server_port
        settings.artifact_dir = tmp_path / "evidence"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield Worker(settings, client.app.state.sessions)
        finally:
            server.shutdown()
            thread.join(timeout=5)
