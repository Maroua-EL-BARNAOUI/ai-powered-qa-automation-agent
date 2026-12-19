from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from qa_agent.domain.jira import JiraCredential, JiraSite


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QA_", env_file=(".env", "../.env"), extra="ignore"
    )

    database_url: SecretStr
    oidc_issuer: str = Field(max_length=512)
    oidc_audience: str = Field(min_length=1)
    oidc_jwks_url: AnyHttpUrl
    oidc_operator_subjects: frozenset[str] = frozenset()
    demo_port: int = Field(default=8765, ge=1024, le=65535)
    artifact_dir: Path = Path(".local/evidence")
    llm_api_key: SecretStr | None = None
    llm_model: str | None = Field(default=None, max_length=128)
    embedding_model: str | None = Field(default=None, max_length=128)
    chroma_url: AnyHttpUrl | None = None
    jira_sites: dict[JiraSite, JiraCredential] = Field(default_factory=dict, repr=False)
    mcp_resource_url: AnyHttpUrl | None = None
    web_origin: AnyHttpUrl | None = None
    web_oidc_client_id: str | None = Field(default=None, min_length=1, max_length=250)
    web_oidc_client_secret: SecretStr | None = None
    web_oidc_audience_parameter: Literal["resource", "audience", "none"] = "resource"

    @field_validator("web_origin")
    @classmethod
    def validate_web_origin(cls, value):
        if value is not None and (
            value.username or value.password or value.query or value.fragment or value.path not in {None, "/"}
            or (value.scheme != "https" and value.host not in {"localhost", "127.0.0.1", "[::1]"})
        ):
            raise ValueError("Configure a bare HTTPS dashboard origin or a loopback HTTP origin.")
        return value

    @property
    def demo_origin(self) -> str:
        return f"http://127.0.0.1:{self.demo_port}"

    @field_validator("oidc_issuer", "oidc_jwks_url", mode="before")
    @classmethod
    def validate_identity_url(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("Identity URLs must exclude surrounding whitespace")
        url = AnyHttpUrl(value)
        if url.username or url.password or url.fragment:
            raise ValueError("Identity URLs must exclude credentials and fragments")
        if url.scheme != "https" and url.host not in {"localhost", "127.0.0.1", "[::1]"}:
            raise ValueError("Identity URLs require HTTPS outside local development")
        return value

    @field_validator("oidc_issuer")
    @classmethod
    def validate_issuer(cls, value: str) -> str:
        if AnyHttpUrl(value).query is not None:
            raise ValueError("OIDC issuer URLs must exclude query parameters")
        return value
