from base64 import urlsafe_b64encode
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from qa_agent.api.main import create_app
from qa_agent.config import Settings


def test_oidc_browser_session_and_project_permissions(postgres_url, monkeypatch):
    issuer = "https://issuer.example.test"
    origin = "https://qa.example.test"
    client_id = "qa-dashboard"
    settings = Settings(
        database_url=postgres_url,
        oidc_issuer=issuer,
        oidc_audience="qa-api",
        oidc_jwks_url=f"{issuer}/keys",
        oidc_operator_subjects={"operator"},
        web_origin=origin,
        web_oidc_client_id=client_id,
    )
    app = create_app(settings)
    controller = app.state.browser_oidc
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def signing_key(_):
        return SimpleNamespace(key=key.public_key())

    monkeypatch.setattr(controller.keys, "get_signing_key_from_jwt", signing_key)
    monkeypatch.setattr(controller.verifier.keys, "get_signing_key_from_jwt", signing_key)
    authorization = {}

    def provider(request):
        if request.url.path == "/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": issuer,
                    "authorization_endpoint": f"{issuer}/authorize",
                    "token_endpoint": f"{issuer}/token",
                },
            )
        assert request.url.path == "/token"
        form = parse_qs(request.content.decode())
        assert form["code"] == ["qa-test-code"]
        assert form["redirect_uri"] == [f"{origin}/api/v1/session/callback"]
        challenge = urlsafe_b64encode(sha256(form["code_verifier"][0].encode()).digest())
        assert challenge.rstrip(b"=").decode() == authorization["code_challenge"][0]
        claims = {
            "iss": issuer,
            "sub": "operator",
            "exp": datetime.now(UTC) + timedelta(minutes=5),
        }
        return httpx.Response(
            200,
            json={
                "access_token": jwt.encode(
                    {**claims, "aud": settings.oidc_audience},
                    key,
                    algorithm="RS256",
                    headers={"kid": "qa-fixture"},
                ),
                "id_token": jwt.encode(
                    {**claims, "aud": client_id, "nonce": authorization["nonce"][0]},
                    key,
                    algorithm="RS256",
                ),
            },
        )

    with (
        httpx.Client(transport=httpx.MockTransport(provider)) as provider_client,
        TestClient(app, base_url=origin, follow_redirects=False) as browser,
    ):
        monkeypatch.setattr(controller, "http", provider_client)
        assert browser.get("/api/v1/session").json() == {
            "authenticated": False,
            "login_enabled": True,
        }
        login = browser.get("/api/v1/session/login")
        assert login.status_code == 303
        assert {"httponly", "secure", "samesite=lax"} <= set(
            login.headers["Set-Cookie"].lower().split("; ")
        )
        authorization.update(parse_qs(urlsplit(login.headers["location"]).query))
        assert authorization["code_challenge_method"] == ["S256"]
        callback_path = "/api/v1/session/callback"
        bad_callback = browser.get(callback_path, params={"state": "é", "code": "qa-test-code"})
        assert bad_callback.headers["location"] == f"{origin}/?login=retry"

        login = browser.get("/api/v1/session/login")
        authorization.update(parse_qs(urlsplit(login.headers["location"]).query))
        params = {"state": authorization["state"][0], "code": "qa-test-code"}
        callback = browser.get(callback_path, params=params)
        assert callback.status_code == 303
        assert callback.headers["location"] == f"{origin}/"
        assert "HttpOnly" in callback.headers["Set-Cookie"]
        assert "Secure" in callback.headers["Set-Cookie"]
        session = browser.get("/api/v1/session").json()
        assert session["authenticated"] is True
        assert session["user"]["is_instance_operator"] is True

        path = "/api/v1/projects"
        data = {"slug": "dashboard", "name": "Dashboard example"}
        csrf = {"X-CSRF-Token": session["csrf_token"]}
        assert browser.post(path, json=data).status_code == 403
        assert browser.post(path, json=data, headers={**csrf, "Origin": issuer}).status_code == 403
        created = browser.post(path, json=data, headers={**csrf, "Origin": origin})
        assert created.status_code == 201, created.text
        dashboard = browser.get(f"{created.headers['location']}/dashboard")
        assert dashboard.status_code == 200, dashboard.text
        assert browser.post("/api/v1/session/logout", headers=csrf).status_code == 204
        assert browser.get("/api/v1/session").json()["authenticated"] is False
        assert (
            browser.get(callback_path, params=params).headers["location"]
            == f"{origin}/?login=retry"
        )
