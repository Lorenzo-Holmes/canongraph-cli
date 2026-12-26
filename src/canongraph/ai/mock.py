from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .protocol import ExtractionRequest, ExtractionResult


class MockProvider:
    """Deterministic provider used by examples and contract tests."""

    def __init__(self, fixture: Path | None = None) -> None:
        self.fixture = fixture

    @property
    def name(self) -> str:
        return "mock"

    def generate(
        self,
        request: ExtractionRequest,
        output_schema: dict[str, Any],
    ) -> ExtractionResult:
        if self.fixture:
            payload = json.loads(self.fixture.read_text(encoding="utf-8"))
        else:
            payload = {"schema_version": "proposal/v1", "candidates": []}
        raw = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            allow_nan=False,
        ).encode("utf-8")
        return ExtractionResult(
            structured_output=payload,
            provider=self.name,
            model="deterministic-fixture",
            model_revision="v1",
            raw_response_hash=hashlib.sha256(raw).hexdigest(),
            usage={"input_tokens": 0, "output_tokens": 0, "estimated_cost": 0},
        )
