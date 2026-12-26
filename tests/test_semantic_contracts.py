from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from canongraph.compiler import compile_project
from canongraph.errors import ProjectLoadError
from canongraph.models import EntityDefinition, ProjectDefinition, TimeExpression
from canongraph.project import init_project
from canongraph.rules import run_rules


def _write(path: Path, payload: object) -> None:
    path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"schema_version": "future/v99"},
        {"entities": [{"id": "bad id", "kind": "character", "name": "A"}]},
        {"entities": [{"id": "character.a", "kind": "", "name": "A"}]},
        {"entities": [{"id": "character.a", "kind": "character", "name": ""}]},
    ],
)
def test_runtime_models_enforce_public_schema_lexical_contract(payload: object) -> None:
    with pytest.raises(ValidationError):
        ProjectDefinition.model_validate(payload)


def test_identifier_model_rejects_empty_or_nonportable_ids() -> None:
    with pytest.raises(ValidationError):
        EntityDefinition.model_validate({"id": "", "kind": "character", "name": "A"})
    with pytest.raises(ValidationError):
        EntityDefinition.model_validate({"id": "角色.a", "kind": "character", "name": "A"})


@pytest.mark.parametrize(
    "value",
    ["NaN", "Infinity", "1e999", float("nan"), float("inf"), float("-inf"), True],
)
def test_story_time_rejects_coerced_or_non_finite_numbers(value: object) -> None:
    with pytest.raises(ValidationError):
        TimeExpression.model_validate({"kind": "exact", "at": value})


def test_story_time_accepts_json_integer_and_float_numbers() -> None:
    assert TimeExpression.model_validate({"kind": "exact", "at": 1}).at == 1.0
    assert TimeExpression.model_validate({"kind": "range", "lower": 1.5, "upper": 2}).upper == 2.0


@pytest.mark.parametrize("yaml_value", ["'NaN'", "'Infinity'", "'1e999'", "1e999"])
def test_compiler_rejects_yaml_time_values_that_pydantic_could_coerce(
    tmp_path: Path,
    yaml_value: str,
) -> None:
    paths = init_project(tmp_path, "Finite time")
    (paths.canon / "events.yaml").write_text(
        "events:\n"
        "  - id: event.invalid-time\n"
        "    segment: seg.main\n"
        "    label: Invalid time\n"
        "    time:\n"
        "      kind: exact\n"
        f"      at: {yaml_value}\n"
        "temporal_constraints: []\n",
        encoding="utf-8",
    )
    with pytest.raises(ProjectLoadError, match="time values must be JSON numbers"):
        compile_project(tmp_path)


def test_quote_must_match_complete_selected_text_and_claim_needs_support(tmp_path: Path) -> None:
    paths = init_project(tmp_path, "Evidence contract")
    (paths.sources / "scene.md").write_text("The complete selected line.\n", encoding="utf-8")
    _write(
        paths.canon / "sources.yaml",
        {"sources": [{"id": "src.scene", "path": "sources/scene.md"}]},
    )
    _write(
        paths.canon / "entities.yaml",
        {"entities": [{"id": "character.a", "kind": "character", "name": "A"}]},
    )
    _write(
        paths.canon / "predicates.yaml",
        {
            "predicates": [
                {
                    "id": "note",
                    "subject_kinds": ["character"],
                    "value_type": "text",
                }
            ]
        },
    )
    _write(
        paths.canon / "events.yaml",
        {
            "events": [
                {
                    "id": "event.one",
                    "segment": "seg.main",
                    "label": "One",
                    "evidence": [
                        {
                            "source": "src.scene",
                            "line_start": 1,
                            "quote": "selected line",
                        }
                    ],
                }
            ],
            "temporal_constraints": [],
        },
    )
    _write(
        paths.canon / "claims.yaml",
        {
            "claims": [
                {
                    "id": "claim.note",
                    "subject": "character.a",
                    "predicate": "note",
                    "value": "A note",
                    "segment": "seg.main",
                    "evidence": [
                        {
                            "source": "src.scene",
                            "line_start": 1,
                            "quote": "The complete selected line.",
                            "role": "mentions",
                        }
                    ],
                }
            ]
        },
    )

    graph = compile_project(tmp_path)
    diagnostics = run_rules(graph)
    invalid_spans = [span for span in graph.evidence_spans.values() if not span.valid]
    assert len(invalid_spans) == 1
    assert invalid_spans[0].issue == "quote does not match selected source lines"
    assert any(
        item.code == "CG009_INVALID_EVIDENCE"
        and item.proof == {"owner": "claim.note", "reason": "missing_supporting_evidence"}
        for item in diagnostics
    )
    assert any(
        item.code == "CG009_INVALID_EVIDENCE"
        and item.proof.get("span") == invalid_spans[0].id
        for item in diagnostics
    )


def test_branch_rule_covers_constraint_alias_and_segment_boundary(tmp_path: Path) -> None:
    paths = init_project(tmp_path, "Branch references")
    (paths.sources / "scene.md").write_text("Evidence.\n", encoding="utf-8")
    evidence = [
        {
            "source": "src.scene",
            "line_start": 1,
            "quote": "Evidence.",
        }
    ]
    _write(
        paths.canon / "sources.yaml",
        {"sources": [{"id": "src.scene", "path": "sources/scene.md"}]},
    )
    _write(
        paths.canon / "segments.yaml",
        {
            "segments": [
                {"id": "seg.common"},
                {
                    "id": "seg.prime",
                    "parent": "seg.common",
                    "edge": "forks",
                    "boundary_event": "event.echo",
                },
                {"id": "seg.echo", "parent": "seg.common", "edge": "forks"},
            ]
        },
    )
    _write(
        paths.canon / "worldlines.yaml",
        {
            "worldlines": [
                {"id": "prime", "route": ["seg.common", "seg.prime"]},
                {"id": "echo", "route": ["seg.common", "seg.echo"]},
            ]
        },
    )
    _write(
        paths.canon / "entities.yaml",
        {
            "entities": [
                {
                    "id": "character.a",
                    "kind": "character",
                    "name": "A",
                    "aliases": [
                        {
                            "value": "Prime A",
                            "segment": "seg.prime",
                            "valid_from": "event.echo",
                        }
                    ],
                }
            ]
        },
    )
    _write(
        paths.canon / "events.yaml",
        {
            "events": [
                {
                    "id": "event.prime",
                    "segment": "seg.prime",
                    "label": "Prime",
                    "evidence": evidence,
                },
                {
                    "id": "event.echo",
                    "segment": "seg.echo",
                    "label": "Echo",
                    "evidence": evidence,
                },
            ],
            "temporal_constraints": [
                {
                    "id": "time.prime-to-echo",
                    "left": "event.prime",
                    "relation": "before",
                    "right": "event.echo",
                    "segment": "seg.prime",
                    "evidence": evidence,
                }
            ],
        },
    )

    diagnostics = [
        item
        for item in run_rules(compile_project(tmp_path))
        if item.code == "CG007_BRANCH_LEAK"
    ]
    relations = {str(item.proof["relation"]) for item in diagnostics}
    assert "boundary_event" in relations
    assert "alias.valid_from:Prime A" in relations
    assert "constraint.right:before" in relations
    assert all(item.worldline == "prime" for item in diagnostics)
