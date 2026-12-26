from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from canongraph.models import ProjectDefinition


ROOT = Path(__file__).parents[1]
FIXTURE = ROOT / "examples" / "harbor-9"


def _load_definition() -> ProjectDefinition:
    merged: dict[str, Any] = {}
    for path in sorted((FIXTURE / "canon").glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for key, value in payload.items():
            if isinstance(value, list):
                merged.setdefault(key, []).extend(value)
            elif isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(value)
            else:
                merged[key] = value
    return ProjectDefinition.model_validate(merged)


def test_harbor_fixture_matches_authoring_contract() -> None:
    definition = _load_definition()
    assert {worldline.id for worldline in definition.worldlines} == {"prime", "echo"}
    assert len(definition.entities) >= 10
    assert len(definition.events) >= 15
    assert len(definition.claims) >= 30


def test_public_draft_2020_12_schema_accepts_harbor_fixture() -> None:
    definition = _load_definition()
    schema = yaml.safe_load((ROOT / "schemas" / "canongraph-v0.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator(schema).validate(
        definition.model_dump(mode="json", by_alias=True, exclude_none=True)
    )


def test_every_harbor_evidence_quote_matches_its_source_lines() -> None:
    definition = _load_definition()
    source_lines = {
        source.id: (FIXTURE / source.path).read_text(encoding="utf-8").splitlines()
        for source in definition.sources
    }
    evidence_groups = [item.evidence for item in definition.events]
    evidence_groups += [item.evidence for item in definition.claims]
    evidence_groups += [item.evidence for item in definition.temporal_constraints]

    evidence_count = 0
    for group in evidence_groups:
        for evidence in group:
            evidence_count += 1
            lines = source_lines[evidence.source]
            line_end = evidence.line_end or evidence.line_start
            selected = "\n".join(lines[evidence.line_start - 1 : line_end])
            if evidence.quote:
                normalize = lambda value: "\n".join(  # noqa: E731 - local contract helper
                    line.rstrip()
                    for line in value.replace("\r\n", "\n").replace("\r", "\n").split("\n")
                ).strip()
                assert normalize(evidence.quote) == normalize(selected)
    assert evidence_count >= 40
