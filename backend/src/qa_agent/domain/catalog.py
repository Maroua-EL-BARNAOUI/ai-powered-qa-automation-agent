from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from typing_extensions import Annotated


class Role(StrEnum):
    VIEWER = "viewer"
    AUTHOR = "qa_author"
    REVIEWER = "qa_reviewer"
    ADMIN = "project_admin"


EDITORS = frozenset({Role.AUTHOR, Role.REVIEWER, Role.ADMIN})
REVIEWERS = frozenset({Role.REVIEWER, Role.ADMIN})


class Priority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Category(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    BOUNDARY = "boundary"
    EDGE = "edge"
    OTHER = "other"


class ReviewState(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


CatalogKey = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9][A-Z0-9-]{1,63}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Detail = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Step(Model):
    instruction: Detail
    expected_result: Detail | None = None


class CaseContent(Model):
    description: Detail
    preconditions: str = Field(default="", max_length=4000)
    expected_result: Detail
    priority: Priority
    category: Category = Category.OTHER
    steps: list[Step] = Field(min_length=1, max_length=50)
