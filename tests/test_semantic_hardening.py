from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

import pytest
import yaml

from canongraph.compiler import compile_project, evidence_span_id
from canongraph.errors import CompilationError, ProjectLoadError
from canongraph.models import Diagnostic
from canongraph.rules import run_rules
from canongraph.storage import write_sqlite
from canongraph.waivers import apply_waivers, load_waivers


def _write_project(
    root: Path,
    payload: dict[str, object],
    *,
    source_text: str | None = None,
) -> Path:
    canon = root / "canon"
    canon.mkdir(parents=True)
    (canon / "all.yaml").write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    if source_text is not None:
        sources = root / "sources"
        sources.mkdir()
        (sources / "story.md").write_text(source_text, encoding="utf-8")
    return root


def _evidence(line: int, quote: str) -> list[dict[str, object]]:
    return [{"source": "src", "line_start": line, "quote": quote}]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {"segments": [{"id": "seg.main"}], "worldlines": []},
            "at least one worldline",
        ),
        (
            {
                "segments": [{"id": "seg.main"}, {"id": "seg.orphan"}],
                "worldlines": [{"id": "main", "route": ["seg.main"]}],
            },
            "not covered.*seg.orphan",
        ),
    ],
)
def test_compile_rejects_missing_worldline_coverage(
    tmp_path: Path,
    payload: dict[str, object],
    message: str,
) -> None:
    _write_project(tmp_path, payload)

    with pytest.raises((CompilationError, ProjectLoadError), match=message):
        compile_project(tmp_path)


def test_reversed_claim_range_is_a_causal_evidence_linked_cycle(
    tmp_path: Path,
) -> None:
    payload: dict[str, object] = {
        "sources": [{"id": "src", "path": "sources/story.md"}],
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "entities": [{"id": "person", "kind": "character", "name": "Person"}],
        "predicates": [
            {
                "id": "status",
                "value_type": "text",
                "cardinality": "one",
                "temporal": "state",
            }
        ],
        "events": [
            {
                "id": "event.early",
                "segment": "seg.main",
                "label": "Early",
                "time": {"kind": "exact", "at": 1},
                "evidence": _evidence(1, "Early event."),
            },
            {
                "id": "event.late",
                "segment": "seg.main",
                "label": "Late",
                "time": {"kind": "exact", "at": 2},
                "evidence": _evidence(2, "Late event."),
            },
        ],
        "claims": [
            {
                "id": "claim.backwards",
                "subject": "person",
                "predicate": "status",
                "value": "active",
                "segment": "seg.main",
                "valid": {"from": "event.late", "to": "event.early"},
                "evidence": _evidence(3, "Backwards claim."),
            }
        ],
    }
    _write_project(
        tmp_path,
        payload,
        source_text="Early event.\nLate event.\nBackwards claim.\n",
    )

    graph = compile_project(tmp_path)
    cycle = next(
        item
        for item in run_rules(graph)
        if item.code == "CG003_TEMPORAL_CYCLE"
    )
    claim = graph.definition.claims[0]
    revision_id = graph.source_revisions["src"].id
    claim_span = evidence_span_id(claim.evidence[0], revision_id)

    assert cycle.claims == ["claim.backwards"]
    assert cycle.proof["claim_ids"] == ["claim.backwards"]
    assert "claim_validity" in cycle.proof["causal_sources"]
    assert claim_span in cycle.evidence


def test_same_time_alias_empty_range_identifies_alias_owner(tmp_path: Path) -> None:
    payload: dict[str, object] = {
        "sources": [{"id": "src", "path": "sources/story.md"}],
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "entities": [
            {
                "id": "person",
                "kind": "character",
                "name": "Person",
                "aliases": [
                    {
                        "value": "P",
                        "segment": "seg.main",
                        "valid_from": "event.a",
                        "valid_to": "event.b",
                    }
                ],
            }
        ],
        "events": [
            {
                "id": "event.a",
                "segment": "seg.main",
                "label": "A",
                "time": {"kind": "exact", "at": 1},
                "evidence": _evidence(1, "Event A."),
            },
            {
                "id": "event.b",
                "segment": "seg.main",
                "label": "B",
                "time": {"kind": "exact", "at": 1},
                "evidence": _evidence(2, "Event B."),
            },
        ],
    }
    _write_project(tmp_path, payload, source_text="Event A.\nEvent B.\n")

    cycle = next(
        item
        for item in run_rules(compile_project(tmp_path))
        if item.code == "CG003_TEMPORAL_CYCLE"
    )

    assert cycle.proof["aliases"] == [
        {
            "entity": "person",
            "alias_index": 0,
            "value": "P",
            "segment": "seg.main",
            "valid_from": "event.a",
            "valid_to": "event.b",
        }
    ]
    assert "alias_validity" in cycle.proof["causal_sources"]


def test_constraint_cycle_links_constraint_proof_and_evidence(tmp_path: Path) -> None:
    payload: dict[str, object] = {
        "sources": [{"id": "src", "path": "sources/story.md"}],
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "events": [
            {
                "id": "event.a",
                "segment": "seg.main",
                "label": "A",
                "evidence": _evidence(1, "Event A."),
            },
            {
                "id": "event.b",
                "segment": "seg.main",
                "label": "B",
                "evidence": _evidence(2, "Event B."),
            },
        ],
        "temporal_constraints": [
            {
                "id": "constraint.ab",
                "left": "event.a",
                "relation": "before",
                "right": "event.b",
                "evidence": _evidence(3, "A before B."),
            },
            {
                "id": "constraint.ba",
                "left": "event.b",
                "relation": "before",
                "right": "event.a",
                "evidence": _evidence(4, "B before A."),
            },
        ],
    }
    _write_project(
        tmp_path,
        payload,
        source_text="Event A.\nEvent B.\nA before B.\nB before A.\n",
    )

    graph = compile_project(tmp_path)
    cycle = next(
        item
        for item in run_rules(graph)
        if item.code == "CG003_TEMPORAL_CYCLE"
    )
    revision_id = graph.source_revisions["src"].id
    constraint_spans = {
        evidence_span_id(ref, revision_id)
        for constraint in graph.definition.temporal_constraints
        for ref in constraint.evidence
    }

    assert cycle.proof["constraint_ids"] == ["constraint.ab", "constraint.ba"]
    assert constraint_spans <= set(cycle.evidence)


def _supersedes_project(claims: list[dict[str, object]]) -> dict[str, object]:
    return {
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "entities": [
            {"id": "person.a", "kind": "character", "name": "A"},
            {"id": "person.b", "kind": "character", "name": "B"},
        ],
        "predicates": [
            {"id": "note", "value_type": "text"},
            {"id": "other", "value_type": "text"},
        ],
        "claims": claims,
    }


@pytest.mark.parametrize(
    ("claims", "message"),
    [
        (
            [
                {
                    "id": "claim.self",
                    "subject": "person.a",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                    "supersedes": ["claim.self"],
                }
            ],
            "cannot supersede itself",
        ),
        (
            [
                {
                    "id": "claim.a",
                    "subject": "person.a",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                    "supersedes": ["claim.b"],
                },
                {
                    "id": "claim.b",
                    "subject": "person.a",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                    "supersedes": ["claim.a"],
                },
            ],
            "supersedes cycle",
        ),
        (
            [
                {
                    "id": "claim.old",
                    "subject": "person.b",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                },
                {
                    "id": "claim.new",
                    "subject": "person.a",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                    "supersedes": ["claim.old"],
                },
            ],
            "subjects differ",
        ),
        (
            [
                {
                    "id": "claim.old",
                    "subject": "person.a",
                    "predicate": "other",
                    "value": "x",
                    "segment": "seg.main",
                },
                {
                    "id": "claim.new",
                    "subject": "person.a",
                    "predicate": "note",
                    "value": "x",
                    "segment": "seg.main",
                    "supersedes": ["claim.old"],
                },
            ],
            "predicates differ",
        ),
    ],
)
def test_compile_rejects_invalid_supersedes_graph(
    tmp_path: Path,
    claims: list[dict[str, object]],
    message: str,
) -> None:
    _write_project(tmp_path, _supersedes_project(claims))

    with pytest.raises(CompilationError, match=message):
        compile_project(tmp_path)


def test_supersedes_selects_active_claims_per_worldline_and_is_in_sqlite(
    tmp_path: Path,
) -> None:
    payload: dict[str, object] = {
        "segments": [
            {"id": "seg.common"},
            {"id": "seg.prime", "parent": "seg.common", "edge": "forks"},
            {"id": "seg.echo", "parent": "seg.common", "edge": "forks"},
        ],
        "worldlines": [
            {"id": "prime", "route": ["seg.common", "seg.prime"]},
            {"id": "echo", "route": ["seg.common", "seg.echo"]},
        ],
        "entities": [
            {"id": "person", "kind": "character", "name": "Person"},
            {"id": "location.a", "kind": "location", "name": "A"},
            {"id": "location.b", "kind": "location", "name": "B"},
        ],
        "predicates": [
            {
                "id": "located_at",
                "value_type": "entity",
                "value_kinds": ["location"],
                "cardinality": "one",
                "temporal": "state",
            }
        ],
        "claims": [
            {
                "id": "claim.old",
                "subject": "person",
                "predicate": "located_at",
                "value": "location.a",
                "segment": "seg.common",
            },
            {
                "id": "claim.prime-correction",
                "subject": "person",
                "predicate": "located_at",
                "value": "location.b",
                "segment": "seg.prime",
                "supersedes": ["claim.old"],
            },
            {
                "id": "claim.echo-conflict",
                "subject": "person",
                "predicate": "located_at",
                "value": "location.b",
                "segment": "seg.echo",
            },
        ],
    }
    _write_project(tmp_path, payload)

    graph = compile_project(tmp_path)
    conflicts = [
        item
        for item in run_rules(graph)
        if item.code == "CG004_SINGLE_VALUE_OVERLAP"
    ]

    assert len(conflicts) == 1
    assert conflicts[0].worldline == "echo"
    assert conflicts[0].claims == ["claim.echo-conflict", "claim.old"]

    database = write_sqlite(graph, tmp_path / "canon.sqlite")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT claim_id, superseded_claim_id FROM claim_supersedes"
        ).fetchall() == [("claim.prime-correction", "claim.old")]
        assert connection.execute(
            "SELECT value FROM metadata WHERE key = 'sqlite_schema_version'"
        ).fetchone() == ("canongraph/sqlite-v2",)
    finally:
        connection.close()


def test_superseded_death_does_not_drive_lifecycle_rules(tmp_path: Path) -> None:
    payload: dict[str, object] = {
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "entities": [{"id": "person", "kind": "character", "name": "Person"}],
        "predicates": [
            {
                "id": "life_status",
                "value_type": "enum",
                "enum": ["alive", "dead"],
                "cardinality": "one",
                "temporal": "state",
            }
        ],
        "events": [
            {
                "id": "event.death",
                "segment": "seg.main",
                "label": "Reported death",
                "time": {"kind": "exact", "at": 1},
            },
            {
                "id": "event.action",
                "segment": "seg.main",
                "label": "Later action",
                "time": {"kind": "exact", "at": 2},
                "participants": [{"entity": "person", "role": "actor"}],
            },
        ],
        "claims": [
            {
                "id": "claim.dead",
                "subject": "person",
                "predicate": "life_status",
                "value": "dead",
                "segment": "seg.main",
                "valid": {"from": "event.death"},
            },
            {
                "id": "claim.alive-correction",
                "subject": "person",
                "predicate": "life_status",
                "value": "alive",
                "segment": "seg.main",
                "supersedes": ["claim.dead"],
            },
        ],
    }
    _write_project(tmp_path, payload)

    diagnostics = run_rules(compile_project(tmp_path))

    assert not any(
        item.code in {"CG004_SINGLE_VALUE_OVERLAP", "CG005_ACTION_AFTER_DEATH"}
        for item in diagnostics
    )


def test_cg004_polarity_timeless_json_equality_and_aggregation(
    tmp_path: Path,
) -> None:
    payload: dict[str, object] = {
        "segments": [{"id": "seg.main"}],
        "worldlines": [{"id": "main", "route": ["seg.main"]}],
        "entities": [{"id": "person", "kind": "character", "name": "Person"}],
        "predicates": [
            {"id": "tags", "value_type": "text", "cardinality": "many"},
            {
                "id": "origin",
                "value_type": "text",
                "cardinality": "one",
                "temporal": "timeless",
            },
            {
                "id": "json_value",
                "value_type": "any",
                "cardinality": "one",
                "temporal": "state",
            },
            {"id": "number_enum", "value_type": "enum", "enum": [1]},
        ],
        "claims": [
            {
                "id": "claim.tag-positive",
                "subject": "person",
                "predicate": "tags",
                "value": "x",
                "segment": "seg.main",
            },
            {
                "id": "claim.tag-negative",
                "subject": "person",
                "predicate": "tags",
                "value": "x",
                "polarity": "negative",
                "segment": "seg.main",
            },
            *[
                {
                    "id": f"claim.origin-{value}",
                    "subject": "person",
                    "predicate": "origin",
                    "value": value,
                    "segment": "seg.main",
                }
                for value in ("a", "b", "c", "d")
            ],
            {
                "id": "claim.json-bool",
                "subject": "person",
                "predicate": "json_value",
                "value": True,
                "segment": "seg.main",
            },
            {
                "id": "claim.json-number",
                "subject": "person",
                "predicate": "json_value",
                "value": 1,
                "segment": "seg.main",
            },
            {
                "id": "claim.enum-bool",
                "subject": "person",
                "predicate": "number_enum",
                "value": True,
                "segment": "seg.main",
            },
        ],
    }
    _write_project(tmp_path, payload)

    diagnostics = run_rules(compile_project(tmp_path))
    conflicts = [
        item
        for item in diagnostics
        if item.code == "CG004_SINGLE_VALUE_OVERLAP"
    ]
    by_predicate = {item.proof["predicate"]: item for item in conflicts}

    assert set(by_predicate) == {"tags", "origin", "json_value"}
    assert by_predicate["tags"].proof["reasons"] == ["polarity_contradiction"]
    assert by_predicate["origin"].proof["conflict_count"] == 6
    assert by_predicate["json_value"].proof["conflict_count"] == 1
    assert sum(item.proof["predicate"] == "origin" for item in conflicts) == 1
    assert any(
        item.code == "CG002_TYPE_MISMATCH"
        and item.claims == ["claim.enum-bool"]
        for item in diagnostics
    )


def test_waiver_recalculation_is_idempotent_and_duplicate_keys_fail(
    tmp_path: Path,
) -> None:
    diagnostic = Diagnostic(
        code="CG_TEST",
        severity="error",
        message="Example",
        fingerprint="fingerprint",
    )
    waivers = [
        {
            "fingerprint": "fingerprint",
            "reason": "Temporary",
            "owner": "team",
            "expires": "2025-01-01",
        }
    ]

    apply_waivers([diagnostic], waivers, as_of=date(2024, 1, 1))
    assert diagnostic.waived is True
    apply_waivers([diagnostic], waivers, as_of=date(2026, 1, 1))
    assert diagnostic.waived is False
    assert diagnostic.waiver_reason is None

    path = tmp_path / "waivers.yaml"
    path.write_text(
        "waivers:\n"
        "  - fingerprint: first\n"
        "    fingerprint: second\n"
        "    reason: Duplicate\n"
        "    owner: team\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate key 'fingerprint'"):
        load_waivers(path)
