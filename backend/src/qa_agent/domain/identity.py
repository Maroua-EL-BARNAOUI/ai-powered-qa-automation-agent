from dataclasses import dataclass


@dataclass(frozen=True)
class Identity:
    issuer: str
    subject: str
    name: str
    operator: bool = False
