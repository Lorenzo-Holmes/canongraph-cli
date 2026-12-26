from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from canongraph.models import (
    EntityDefinition,
    EvidenceRef,
    PredicateDefinition,
    ProjectDefinition,
    TimeExpression,
)


ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("line_start", ["1", True, 1.5])
def test_runtime_does_not_coerce_schema_integer_fields(line_start: object) -> None:
    with pytest.raises(ValidationError):
        EvidenceRef.model_validate({"source": "source.main", "line_start": line_start})


def test_runtime_enforces_schema_non_empty_nested_strings() -> None:
    with pytest.raises(ValidationError):
        EntityDefinition.model_validate(
            {"id": "entity.one", "kind": "character", "name": "One", "aliases": [""]}
        )
    with pytest.raises(ValidationError):
        PredicateDefinition.model_validate(
            {"id": "predicate.one", "subject_kinds": [""]}
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "unknown", "at": 1},
        {"at": 1},
        {"kind": "exact", "at": 1, "lower": 0},
        {"kind": "ordinal", "at": 1, "upper": 2},
        {"kind": "range", "lower": 1, "upper": 2, "at": 1},
    ],
)
def test_time_kind_rejects_irrelevant_numeric_fields(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        TimeExpression.model_validate(payload)

    schema = json.loads((ROOT / "schemas" / "events.schema.json").read_text(encoding="utf-8"))
    document = {
        "events": [
            {
                "id": "event.one",
                "segment": "segment.main",
                "label": "One",
                "time": payload,
            }
        ]
    }
    assert list(Draft202012Validator(schema).iter_errors(document))


def test_public_and_bundled_schema_sets_remain_identical() -> None:
    public = ROOT / "schemas"
    bundled = ROOT / "src" / "canongraph" / "schemas"
    names = sorted(path.name for path in public.glob("*.json"))
    assert len(names) == 9
    for name in names:
        assert (public / name).read_bytes() == (bundled / name).read_bytes()
        Draft202012Validator.check_schema(
            json.loads((public / name).read_text(encoding="utf-8"))
        )


def test_merged_project_requires_at_least_one_worldline() -> None:
    with pytest.raises(ValidationError):
        ProjectDefinition.model_validate({})

    schema = json.loads(
        (ROOT / "schemas" / "canongraph-v0.schema.json").read_text(encoding="utf-8")
    )
    assert list(Draft202012Validator(schema).iter_errors({}))
