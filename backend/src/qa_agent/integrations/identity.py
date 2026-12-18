from typing import Protocol

import jwt
from jwt import PyJWKClient
from jwt.exceptions import InvalidTokenError, PyJWKClientConnectionError, PyJWKClientError

from qa_agent.config import Settings
from qa_agent.domain.errors import Problem
from qa_agent.domain.identity import Identity


class TokenVerifier(Protocol):
    def verify(self, token: str) -> Identity: ...


def invalid_token() -> Problem:
    return Problem(401, "authentication_required", "A valid API access token is required.")


class OidcVerifier:
    def __init__(self, settings: Settings, *, strict_audience: bool = False):
        self.settings = settings
        self.strict_audience = strict_audience
        self.keys = PyJWKClient(str(settings.oidc_jwks_url), timeout=5)

    def verify(self, token: str) -> Identity:
        try:
            header = jwt.get_unverified_header(token)
            if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
                raise invalid_token()
            key = self.keys.get_signing_key_from_jwt(token).key
            claims = jwt.decode(
                token,
                key,
                algorithms=["RS256"],
                audience=self.settings.oidc_audience,
                issuer=self.settings.oidc_issuer,
                options={
                    "require": ["iss", "sub", "aud", "exp"],
                    "strict_aud": self.strict_audience,
                },
            )
        except PyJWKClientConnectionError as exc:
            raise Problem(503, "dependency_unavailable", "Identity keys are unavailable.") from exc
        except (InvalidTokenError, PyJWKClientError) as exc:
            raise invalid_token() from exc
        subject = claims["sub"]
        if not subject or len(subject) > 255 or claims.get("token_use", "access") != "access":
            raise invalid_token()
        name = claims.get("name")
        display_name = name.strip()[:160] if isinstance(name, str) else ""
        scope = claims.get("scope", claims.get("scp", ""))
        scopes = (
            scope.split() if isinstance(scope, str) else scope if isinstance(scope, list) else []
        )
        client = claims.get("client_id", claims.get("azp"))
        return Identity(
            self.settings.oidc_issuer,
            subject,
            display_name or subject[:160],
            subject in self.settings.oidc_operator_subjects,
            scopes=frozenset(value for value in scopes if isinstance(value, str)),
            expires_at=int(claims["exp"]),
            client_id=client if isinstance(client, str) else None,
        )
