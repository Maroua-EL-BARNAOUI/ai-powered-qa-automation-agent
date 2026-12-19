import base64
import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
import jwt
from jwt import PyJWKClient, PyJWTError
from sqlalchemy import delete, select

from qa_agent.application.common import resolve_user
from qa_agent.domain.errors import Problem
from qa_agent.persistence.browser_models import BrowserSession, PendingLogin
from qa_agent.persistence.models import User, now

SESSION_COOKIE = "qa_web_session"
FLOW_COOKIE = "qa_web_oidc_state"
SESSION_TTL = timedelta(hours=8)
FLOW_TTL = timedelta(minutes=10)
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def hash_token(value):
    return hashlib.sha256(value.encode()).hexdigest()


def b64(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def invalid_flow():
    return Problem(
        400, "invalid_login_flow", "The sign-in attempt expired or is invalid. Sign in again."
    )


def oauth_endpoint(value):
    if not isinstance(value, str):
        raise ValueError("OIDC endpoint missing")
    url = urlsplit(value)
    if (
        not url.hostname
        or url.username
        or url.password
        or url.fragment
        or (
            url.scheme != "https"
            and not (url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"})
        )
    ):
        raise ValueError("OIDC endpoint requires a trusted HTTP origin")
    return value


class BrowserOidc:
    def __init__(self, settings, sessions, verifier):
        self.settings = settings
        self.sessions = sessions
        self.verifier = verifier
        self.http = httpx.Client(timeout=10, follow_redirects=False, trust_env=False)
        self.keys = PyJWKClient(str(settings.oidc_jwks_url), timeout=5)
        self.cached_discovery = None

    @property
    def enabled(self):
        return bool(self.settings.web_origin and self.settings.web_oidc_client_id)

    @property
    def origin(self):
        return str(self.settings.web_origin).rstrip("/")

    @property
    def secure(self):
        return self.origin.startswith("https://")

    @property
    def callback(self):
        return f"{self.origin}/api/v1/session/callback"

    def _discovery(self):
        if self.cached_discovery is not None:
            return self.cached_discovery
        try:
            url = self.settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
            response = self.http.get(url)
            response.raise_for_status()
            metadata = response.json()
            if metadata["issuer"] != self.settings.oidc_issuer:
                raise ValueError("OIDC issuer mismatch")
            endpoints = {
                "authorization_endpoint": oauth_endpoint(metadata["authorization_endpoint"]),
                "token_endpoint": oauth_endpoint(metadata["token_endpoint"]),
            }
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as error:
            raise Problem(
                503, "oidc_unavailable", "The identity provider is unavailable."
            ) from error
        self.cached_discovery = endpoints
        return endpoints

    def start(self):
        if not self.enabled:
            raise Problem(
                503, "web_login_unconfigured", "Configure the browser identity provider client."
            )
        endpoints = self._discovery()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        nonce = secrets.token_urlsafe(32)
        with self.sessions.begin() as db:
            db.execute(delete(PendingLogin).where(PendingLogin.expires_at <= now()))
            db.execute(delete(BrowserSession).where(BrowserSession.expires_at <= now()))
            db.add(
                PendingLogin(
                    state_hash=hash_token(state),
                    verifier=verifier,
                    nonce=nonce,
                    expires_at=now() + FLOW_TTL,
                )
            )
        query = {
            "response_type": "code",
            "scope": "openid profile",
            "client_id": self.settings.web_oidc_client_id,
            "redirect_uri": self.callback,
            "state": state,
            "nonce": nonce,
            "code_challenge": b64(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
        }
        if self.settings.web_oidc_audience_parameter != "none":
            query[self.settings.web_oidc_audience_parameter] = self.settings.oidc_audience
        return str(httpx.URL(endpoints["authorization_endpoint"]).copy_merge_params(query)), state

    def _consume(self, state, cookie):
        if (
            not state
            or not cookie
            or len(cookie) > 100
            or not hmac.compare_digest(state.encode(), cookie.encode())
        ):
            raise invalid_flow()
        with self.sessions.begin() as db:
            row = db.scalar(
                select(PendingLogin)
                .where(
                    PendingLogin.state_hash == hash_token(state),
                    PendingLogin.expires_at > now(),
                )
                .with_for_update()
            )
            if row is None:
                raise invalid_flow()
            verifier, nonce = row.verifier, row.nonce
            db.delete(row)
        return verifier, nonce

    def finish(self, *, code, state, cookie, previous_cookie):
        if not self.enabled or not code:
            raise invalid_flow()
        verifier, nonce = self._consume(state, cookie)
        endpoint = self._discovery()["token_endpoint"]
        auth = None
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": self.callback,
            "code_verifier": verifier,
        }
        secret = self.settings.web_oidc_client_secret
        if secret:
            auth = (self.settings.web_oidc_client_id, secret.get_secret_value())
        else:
            data["client_id"] = self.settings.web_oidc_client_id
        try:
            response = self.http.post(endpoint, data=data, auth=auth)
            response.raise_for_status()
            tokens = response.json()
            id_token, access_token = tokens["id_token"], tokens["access_token"]
            identity = self.verifier.verify(access_token)
            claims = jwt.decode(
                id_token,
                self.keys.get_signing_key_from_jwt(id_token).key,
                algorithms=["RS256"],
                audience=self.settings.web_oidc_client_id,
                issuer=self.settings.oidc_issuer,
                options={"require": ["exp", "iss", "aud", "sub", "nonce"]},
            )
            token_nonce = claims["nonce"]
            audience = claims["aud"]
            if (
                not isinstance(token_nonce, str)
                or not hmac.compare_digest(nonce, token_nonce)
                or identity.subject != claims["sub"]
                or (
                    isinstance(audience, list)
                    and len(audience) > 1
                    and claims.get("azp") != self.settings.web_oidc_client_id
                )
                or (claims.get("azp") and claims["azp"] != self.settings.web_oidc_client_id)
            ):
                raise ValueError("OIDC identity binding mismatch")
            access_hash = claims.get("at_hash")
            if access_hash is not None and (
                not isinstance(access_hash, str)
                or not hmac.compare_digest(
                    b64(hashlib.sha256(access_token.encode()).digest()[:16]),
                    access_hash,
                )
            ):
                raise ValueError("OIDC access token hash mismatch")
            expiry = min(
                now() + SESSION_TTL,
                datetime.fromtimestamp(claims["exp"], UTC),
                datetime.fromtimestamp(identity.expires_at, UTC),
            )
        except (
            httpx.HTTPError,
            PyJWTError,
            Problem,
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
        ) as error:
            raise invalid_flow() from error
        if expiry <= now():
            raise invalid_flow()
        session = secrets.token_urlsafe(32)
        with self.sessions.begin() as db:
            user = resolve_user(db, identity)
            if previous_cookie and len(previous_cookie) <= 128:
                db.execute(
                    delete(BrowserSession).where(
                        BrowserSession.session_hash == hash_token(previous_cookie)
                    )
                )
            db.add(
                BrowserSession(
                    user_id=user.id,
                    session_hash=hash_token(session),
                    csrf_token=secrets.token_urlsafe(32),
                    expires_at=expiry,
                )
            )
        return session, max(1, int((expiry - now()).total_seconds()))

    def read(self, db, raw):
        if not self.enabled or not raw or len(raw) > 128:
            return None
        row = db.scalar(
            select(BrowserSession).where(
                BrowserSession.session_hash == hash_token(raw),
                BrowserSession.expires_at > now(),
            )
        )
        if row is None:
            return None
        user = db.get(User, row.user_id)
        if user is None or user.disabled_at is not None or user.issuer != self.settings.oidc_issuer:
            return None
        return user, row

    def protect(self, request, row):
        if request.method in SAFE_METHODS:
            return
        origin = request.headers.get("Origin")
        supplied = request.headers.get("X-CSRF-Token", "")
        if (origin and origin != self.origin) or not hmac.compare_digest(
            supplied.encode(), row.csrf_token.encode()
        ):
            raise Problem(
                403, "csrf_validation_failed", "Reload the dashboard before submitting changes."
            )

    def end(self, db, request):
        result = self.read(db, request.cookies.get(SESSION_COOKIE))
        if result:
            _, row = result
            self.protect(request, row)
            db.delete(row)
