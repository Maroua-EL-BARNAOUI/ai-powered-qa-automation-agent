from dataclasses import dataclass, field


@dataclass
class Problem(Exception):
    status: int
    code: str
    detail: str
    errors: list[dict] = field(default_factory=list)


def missing() -> Problem:
    return Problem(404, "resource_not_found", "The requested resource is unavailable.")


def denied() -> Problem:
    return Problem(403, "permission_denied", "The action requires a project permission.")


def conflict(code: str, detail: str) -> Problem:
    return Problem(409, code, detail)
