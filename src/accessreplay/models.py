from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Slug = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]
Title = Annotated[
    str,
    StringConstraints(
        min_length=1, max_length=90, strip_whitespace=True, pattern=r"^[^\x00-\x1f]+$"
    ),
]
Reason = Annotated[
    str,
    StringConstraints(min_length=8, max_length=500, strip_whitespace=True, pattern=r"^[^\x00]+$"),
]
Role = Literal["reviewer", "security", "editor", "auditor"]
Lane = Literal["reviewer", "security"]
Environment = Literal["prod", "stage", "shared"]
Action = Literal["read", "write", "export", "deploy"]
Effect = Literal["deny", "allow", "approval"]
Status = Literal["pending", "active", "expired", "rejected", "revoked", "superseded"]
Minutes = Annotated[int, Field(ge=1, le=1440, strict=True)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Person(Model):
    id: Slug
    name: Title
    groups: tuple[Slug, ...] = Field(max_length=20)
    clearance: int = Field(ge=0, le=3, strict=True)
    roles: tuple[Role, ...] = Field(default=(), max_length=4)


class Resource(Model):
    id: Slug
    name: Title
    environment: Environment
    level: int = Field(ge=0, le=3, strict=True)
    actions: tuple[Action, ...] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def unique_actions(self) -> "Resource":
        if len(set(self.actions)) != len(self.actions):
            raise ValueError("duplicate action")
        return self


class Terms(Model):
    max_minutes: Minutes
    security_review: bool = Field(default=False, strict=True)

    @property
    def lanes(self) -> tuple[Lane, ...]:
        return ("reviewer", "security") if self.security_review else ("reviewer",)


class Rule(Model):
    id: Slug
    effect: Effect
    groups: tuple[Slug, ...] = Field(default=(), max_length=50)
    resources: tuple[Slug, ...] = Field(default=(), max_length=100)
    environments: tuple[Environment, ...] = Field(default=(), max_length=3)
    actions: tuple[Action, ...] = Field(min_length=1, max_length=4)
    terms: Terms | None = None

    @model_validator(mode="after")
    def approval_terms(self) -> "Rule":
        if (self.effect == "approval") != (self.terms is not None):
            raise ValueError("only approval rules require terms")
        return self


class Policy(Model):
    rules: tuple[Rule, ...] = Field(max_length=80)

    @model_validator(mode="after")
    def unique_names(self) -> "Policy":
        if len({rule.id for rule in self.rules}) != len(self.rules):
            raise ValueError("duplicate rule id")
        return self

    def validate_targets(self, people: tuple[Person, ...], assets: tuple[Resource, ...]) -> None:
        groups = {group for person in people for group in person.groups}
        resources = {r.id for r in assets}
        for rule in self.rules:
            if set(rule.groups) - groups or set(rule.resources) - resources:
                raise ValueError(f"unknown group or resource in {rule.id}")


class Definition(Model):
    name: Title
    people: tuple[Person, ...] = Field(min_length=1, max_length=250)
    resources: tuple[Resource, ...] = Field(min_length=1, max_length=100)
    policy: Policy

    @model_validator(mode="after")
    def references(self) -> "Definition":
        if len({p.id for p in self.people}) != len(self.people):
            raise ValueError("duplicate principal")
        if len({r.id for r in self.resources}) != len(self.resources):
            raise ValueError("duplicate resource")
        self.policy.validate_targets(self.people, self.resources)
        return self


class Target(Model):
    subject: Slug
    resource: Slug
    action: Action


class Decision(Model):
    effect: Effect
    reason: str
    matched: tuple[str, ...] = ()
    terms: Terms | None = None
    grant: int | None = None


class Approval(Model):
    lane: Lane
    actor: str
    at: datetime
    reason: str


class Ticket(Model):
    id: int
    target: Target
    reason: str
    requested: datetime
    minutes: int
    terms: Terms
    approvals: tuple[Approval, ...] = ()
    closed: Literal["rejected", "revoked", "superseded"] | None = None
    deadline: datetime
    expires: datetime | None = None
    updated: int

    def status(self, at: datetime) -> Status:
        if self.closed:
            return self.closed
        if self.expires is not None:
            return "active" if self.expires > at else "expired"
        return "pending" if self.deadline > at else "expired"


class Proposal(Model):
    id: int
    author: str
    base: int
    reason: str
    policy: Policy
    result: Literal["published", "rejected"] | None = None


class State(Model):
    directory: Definition
    revision: int = 1
    suspended: tuple[str, ...] = ()
    tickets: tuple[Ticket, ...] = ()
    proposals: tuple[Proposal, ...] = ()


class Ask(Model):
    kind: Literal["request"]
    resource: Slug
    action: Action
    minutes: Minutes
    reason: Reason


class Review(Model):
    kind: Literal["review"]
    ticket: int = Field(gt=0, strict=True)
    expected: int = Field(gt=0, strict=True)
    lane: Lane
    approve: bool = Field(strict=True)
    reason: Reason


class Revoke(Model):
    kind: Literal["revoke"]
    ticket: int = Field(gt=0, strict=True)
    expected: int = Field(gt=0, strict=True)
    reason: Reason


class Propose(Model):
    kind: Literal["propose"]
    base: int = Field(gt=0, strict=True)
    policy: Policy
    reason: Reason


class Publish(Model):
    kind: Literal["publish"]
    proposal: int = Field(gt=0, strict=True)
    approve: bool = Field(strict=True)
    reason: Reason


class Suspend(Model):
    kind: Literal["suspend"]
    person: Slug
    disabled: bool = Field(strict=True)
    reason: Reason


class Check(Model):
    kind: Literal["check"]
    target: Target


Command = Annotated[
    Ask | Review | Revoke | Propose | Publish | Suspend | Check, Field(discriminator="kind")
]
