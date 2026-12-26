from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)


Identifier = Annotated[
    str,
    StringConstraints(
        min_length=1,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]*$",
    ),
]
NonEmptyString = Annotated[str, StringConstraints(min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class EvidenceRef(StrictModel):
    source: Identifier
    line_start: int = Field(ge=1)
    line_end: int | None = Field(default=None, ge=1)
    quote: str | None = None
    role: Literal["supports", "contradicts", "mentions"] = "supports"

    @field_validator("line_start", "line_end", mode="before")
    @classmethod
    def strict_integer_lines(cls, value: Any) -> Any:
        if value is None:
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("evidence line values must be JSON integers")
        if isinstance(value, float) and not value.is_integer():
            raise ValueError("evidence line values must be JSON integers")
        return int(value)

    @model_validator(mode="after")
    def valid_line_range(self) -> "EvidenceRef":
        if self.line_end is not None and self.line_end < self.line_start:
            raise ValueError("line_end must be greater than or equal to line_start")
        return self


class SourceDefinition(StrictModel):
    id: Identifier
    path: NonEmptyString
    title: str | None = None
    canonicality: Literal["canon", "secondary", "noncanon", "unknown"] = "canon"
    edition: str | None = None
    language: str | None = None


class SegmentDefinition(StrictModel):
    id: Identifier
    parent: Identifier | None = None
    edge: Literal["continues", "forks"] = "continues"
    boundary_event: Identifier | None = None
    label: str | None = None


class WorldlineDefinition(StrictModel):
    id: Identifier
    route: list[Identifier] = Field(min_length=1)
    label: str | None = None


class AliasDefinition(StrictModel):
    value: NonEmptyString
    segment: Identifier | None = None
    valid_from: Identifier | None = None
    valid_to: Identifier | None = None


class EntityDefinition(StrictModel):
    id: Identifier
    kind: NonEmptyString
    name: NonEmptyString
    aliases: list[NonEmptyString | AliasDefinition] = Field(default_factory=list)
    description: str | None = None


class TimeExpression(StrictModel):
    kind: Literal["exact", "range", "ordinal", "unknown"] = "unknown"
    at: float | None = None
    lower: float | None = None
    upper: float | None = None
    label: str | None = None

    @field_validator("at", "lower", "upper", mode="before")
    @classmethod
    def strict_finite_number(cls, value: Any) -> Any:
        if value is None:
            return value
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("time values must be JSON numbers, not coerced strings")
        if not math.isfinite(float(value)):
            raise ValueError("time values must be finite")
        return value

    @model_validator(mode="after")
    def validate_shape(self) -> "TimeExpression":
        if self.kind in {"exact", "ordinal"}:
            if self.at is None:
                raise ValueError(f"time kind {self.kind!r} requires 'at'")
            if self.lower is not None or self.upper is not None:
                raise ValueError(f"time kind {self.kind!r} does not accept lower/upper")
        if self.kind == "range":
            if self.lower is None or self.upper is None:
                raise ValueError("time kind 'range' requires lower and upper")
            if self.lower > self.upper:
                raise ValueError("time lower must not exceed upper")
            if self.at is not None:
                raise ValueError("time kind 'range' does not accept 'at'")
        if self.kind == "unknown" and any(
            value is not None for value in (self.at, self.lower, self.upper)
        ):
            raise ValueError("time kind 'unknown' does not accept numeric fields")
        return self


class Participant(StrictModel):
    entity: Identifier
    role: str = "participant"


class EventDefinition(StrictModel):
    id: Identifier
    segment: Identifier
    kind: str = "event"
    label: NonEmptyString
    time: TimeExpression = Field(default_factory=TimeExpression)
    location: Identifier | None = None
    participants: list[Participant] = Field(default_factory=list)
    uses: list[Identifier] = Field(default_factory=list)
    references: list[Identifier] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ValidRange(StrictModel):
    from_event: Identifier | None = Field(default=None, alias="from")
    to_event: Identifier | None = Field(default=None, alias="to")


class ClaimDefinition(StrictModel):
    id: Identifier
    subject: Identifier
    predicate: Identifier
    value: Any
    segment: Identifier
    valid: ValidRange = Field(default_factory=ValidRange)
    assertion_mode: Literal[
        "fact",
        "belief",
        "rumor",
        "hypothesis",
        "counterfactual",
        "dream",
    ] = "fact"
    polarity: Literal["positive", "negative"] = "positive"
    supersedes: list[Identifier] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)


class PredicateDefinition(StrictModel):
    id: Identifier
    subject_kinds: list[NonEmptyString] = Field(default_factory=list)
    value_type: Literal["entity", "event", "enum", "number", "text", "boolean", "any"] = "any"
    value_kinds: list[NonEmptyString] = Field(default_factory=list)
    enum: list[Any] = Field(default_factory=list)
    cardinality: Literal["one", "many"] = "many"
    temporal: Literal["timeless", "state", "instant"] = "timeless"


class TemporalConstraintDefinition(StrictModel):
    id: Identifier
    left: Identifier
    relation: Literal["before", "after", "same_time", "overlaps"]
    right: Identifier
    segment: Identifier | None = None
    evidence: list[EvidenceRef] = Field(default_factory=list)


class ProjectDefinition(StrictModel):
    schema_version: Literal["canongraph/v0"] = "canongraph/v0"
    project: dict[str, Any] = Field(default_factory=dict)
    sources: list[SourceDefinition] = Field(default_factory=list)
    segments: list[SegmentDefinition] = Field(default_factory=list)
    worldlines: list[WorldlineDefinition]
    entities: list[EntityDefinition] = Field(default_factory=list)
    events: list[EventDefinition] = Field(default_factory=list)
    predicates: list[PredicateDefinition] = Field(default_factory=list)
    claims: list[ClaimDefinition] = Field(default_factory=list)
    temporal_constraints: list[TemporalConstraintDefinition] = Field(default_factory=list)

    @field_validator("worldlines")
    @classmethod
    def at_least_one_worldline(
        cls,
        value: list[WorldlineDefinition],
    ) -> list[WorldlineDefinition]:
        if not value:
            raise ValueError("Project must define at least one worldline")
        return value


class SourceRevision(StrictModel):
    id: str
    source_id: str
    path: str
    content_sha256: str
    line_count: int
    edition: str | None = None


class EvidenceSpan(StrictModel):
    id: str
    source_revision_id: str
    source_id: str
    line_start: int
    line_end: int
    text: str
    quote_sha256: str
    valid: bool = True
    issue: str | None = None


class Diagnostic(StrictModel):
    code: str
    severity: Literal["error", "warning", "note"]
    message: str
    worldline: str | None = None
    claims: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    evidence: list[str] = Field(default_factory=list)
    proof: dict[str, Any] = Field(default_factory=dict)
    suggestions: list[str] = Field(default_factory=list)
    fingerprint: str = ""
    waived: bool = False
    waiver_reason: str | None = None


@dataclass
class CompiledGraph:
    root: Path
    definition: ProjectDefinition
    normalized: dict[str, Any]
    build_hash: str
    source_revisions: dict[str, SourceRevision] = field(default_factory=dict)
    evidence_spans: dict[str, EvidenceSpan] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    event_graphs: dict[str, Any] = field(default_factory=dict)
    event_times: dict[str, float] = field(default_factory=dict)

    @property
    def error_count(self) -> int:
        return sum(d.severity == "error" and not d.waived for d in self.diagnostics)

    @property
    def warning_count(self) -> int:
        return sum(d.severity == "warning" and not d.waived for d in self.diagnostics)
