from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ExtractionRequest:
    task: str
    source_revision_id: str
    spans: tuple[dict[str, Any], ...]
    known_entities: tuple[dict[str, Any], ...] = ()
    allowed_predicates: tuple[str, ...] = ()
    worldlines: tuple[str, ...] = ()
    prompt_version: str = "extract-claims.v1"
    ontology_version: str = "canongraph/v0"


@dataclass(frozen=True)
class ExtractionResult:
    structured_output: dict[str, Any]
    provider: str
    model: str
    model_revision: str | None = None
    raw_response_hash: str = ""
    usage: dict[str, Any] = field(default_factory=dict)


class StructuredModelProvider(Protocol):
    """Provider-neutral structured generation boundary."""

    @property
    def name(self) -> str: ...

    def generate(
        self,
        request: ExtractionRequest,
        output_schema: dict[str, Any],
    ) -> ExtractionResult: ...
