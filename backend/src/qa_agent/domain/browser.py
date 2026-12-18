from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from qa_agent.domain.catalog import Model, Name

ActionText = Annotated[str, StringConstraints(min_length=1, max_length=500)]
TestId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,79}$")]


class TestIdLocator(Model):
    by: Literal["test_id"]
    value: TestId


class RoleLocator(Model):
    by: Literal["role"]
    role: Literal["button", "textbox", "spinbutton", "heading", "status", "alert", "link"]
    name: Name


Locator = Annotated[TestIdLocator | RoleLocator, Field(discriminator="by")]


class OpenRoute(Model):
    action: Literal["open_route"]
    route: Literal["cart"]


class Fill(Model):
    action: Literal["fill"]
    locator: Locator
    value: ActionText | None = None
    fixture: Literal["minimum_quantity", "maximum_quantity", "above_maximum"] | None = None

    @model_validator(mode="after")
    def one_value(self):
        if (self.value is None) == (self.fixture is None):
            raise ValueError("Provide a literal value or a registered demo fixture")
        return self


class Click(Model):
    action: Literal["click"]
    locator: Locator


class AssertValue(Model):
    action: Literal["assert_value"]
    locator: Locator
    expected: ActionText


class AssertText(Model):
    action: Literal["assert_text"]
    locator: Locator
    expected: ActionText


BrowserStep = Annotated[
    OpenRoute | Fill | Click | AssertValue | AssertText, Field(discriminator="action")
]


class BindingSpec(Model):
    schema_version: Literal[1] = 1
    steps: list[BrowserStep] = Field(min_length=2, max_length=20)

    @model_validator(mode="after")
    def validate_sequence(self):
        if not isinstance(self.steps[0], OpenRoute):
            raise ValueError("Start with a registered route")
        if not any(isinstance(step, (AssertText, AssertValue)) for step in self.steps):
            raise ValueError("Include at least one assertion")
        return self


class EnvironmentCreate(Model):
    slug: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{1,63}$")]
    name: Name
    target: Literal["demo_cart"]


class EnvironmentPatch(Model):
    name: Name | None = None
    enabled: bool | None = None
    target: Literal["demo_cart"] | None = None

    @model_validator(mode="after")
    def some_change(self):
        if self.name is None and self.enabled is None and self.target is None:
            raise ValueError("Specify an environment change")
        return self


class RunSelection(Model):
    case_revision_id: UUID
    binding_id: UUID


class RunRequest(Model):
    environment_id: UUID
    suite_id: UUID | None = None
    items: list[RunSelection] | None = Field(default=None, min_length=1, max_length=25)
    requirement_revision_ids: list[UUID] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def one_selection(self):
        if (self.suite_id is None) == (self.items is None):
            raise ValueError("Specify a suite or explicit items")
        return self
