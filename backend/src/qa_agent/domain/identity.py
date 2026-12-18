from dataclasses import dataclass


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str
    name: str
    operator: bool = False
    scopes: frozenset[str] = frozenset()
    expires_at: int | None = None
    client_id: str | None = None
