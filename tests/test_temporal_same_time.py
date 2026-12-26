from __future__ import annotations

from pathlib import Path

import networkx as nx

from canongraph.models import CompiledGraph, ProjectDefinition, ValidRange
from canongraph.rules import run_rules
from canongraph.temporal import (
    build_event_graphs,
    event_precedes,
    event_precedes_or_same,
    events_comparable,
    validity_range_contains_event,
    validity_ranges_overlap,
)


def _definition(constraints: list[dict[str, str]]) -> ProjectDefinition:
    return ProjectDefinition.model_validate(
        {
            "segments": [{"id": "seg.main"}],
            "worldlines": [{"id": "main", "route": ["seg.main"]}],
            "events": [
                {"id": "event.a", "segment": "seg.main", "label": "A"},
                {"id": "event.b", "segment": "seg.main", "label": "B"},
                {"id": "event.c", "segment": "seg.main", "label": "C"},
                {"id": "event.d", "segment": "seg.main", "label": "D"},
            ],
            "temporal_constraints": constraints,
        }
    )


def _compiled(definition: ProjectDefinition) -> CompiledGraph:
    return CompiledGraph(
        root=Path("."),
        definition=definition,
        normalized={},
        build_hash="test",
        event_graphs=build_event_graphs(definition),
    )


def _edge_snapshot(graph: nx.DiGraph) -> list[tuple[str, str, dict[str, object]]]:
    return [
        (left, right, dict(data))
        for left, right, data in sorted(
            graph.edges(data=True), key=lambda item: (item[0], item[1])
        )
    ]


def test_same_time_alone_is_equivalence_not_a_cycle() -> None:
    definition = _definition(
        [
            {
                "id": "constraint.same-ab",
                "left": "event.a",
                "relation": "same_time",
                "right": "event.b",
            }
        ]
    )
    graph = build_event_graphs(definition)["main"]

    assert list(graph.edges) == []
    assert nx.is_directed_acyclic_graph(graph)
    assert graph.graph["same_time_classes"] == [("event.a", "event.b")]
    assert not event_precedes(graph, "event.a", "event.b")
    assert not event_precedes(graph, "event.b", "event.a")
    assert event_precedes_or_same(graph, "event.a", "event.b")
    assert event_precedes_or_same(graph, "event.b", "event.a")
    assert events_comparable(graph, "event.a", "event.b")
    assert not any(
        item.code == "CG003_TEMPORAL_CYCLE"
        for item in run_rules(_compiled(definition))
    )


def test_same_time_propagation_exposes_cycle_to_existing_rule() -> None:
    definition = _definition(
        [
            {
                "id": "constraint.same-ab",
                "left": "event.a",
                "relation": "same_time",
                "right": "event.b",
            },
            {
                "id": "constraint.b-before-c",
                "left": "event.b",
                "relation": "before",
                "right": "event.c",
            },
            {
                "id": "constraint.c-before-a",
                "left": "event.c",
                "relation": "before",
                "right": "event.a",
            },
        ]
    )
    graph = build_event_graphs(definition)["main"]

    assert graph.has_edge("event.a", "event.c")
    assert graph.has_edge("event.b", "event.c")
    assert graph.has_edge("event.c", "event.a")
    assert graph.has_edge("event.c", "event.b")
    assert set(next(component for component in nx.strongly_connected_components(graph) if len(component) > 1)) == {
        "event.a",
        "event.b",
        "event.c",
    }
    # Equality still wins for pairwise query semantics even though the graph is
    # intentionally inconsistent and contains a strict path through event.c.
    assert not event_precedes(graph, "event.a", "event.b")
    assert event_precedes_or_same(graph, "event.a", "event.b")

    cycles = [
        item
        for item in run_rules(_compiled(definition))
        if item.code == "CG003_TEMPORAL_CYCLE"
    ]
    assert len(cycles) == 1
    assert cycles[0].events == ["event.a", "event.b", "event.c"]


def test_precedence_and_validity_queries_use_same_time_classes() -> None:
    definition = _definition(
        [
            {
                "id": "constraint.same-ab",
                "left": "event.a",
                "relation": "same_time",
                "right": "event.b",
            },
            {
                "id": "constraint.b-before-c",
                "left": "event.b",
                "relation": "before",
                "right": "event.c",
            },
            {
                "id": "constraint.c-before-d",
                "left": "event.c",
                "relation": "before",
                "right": "event.d",
            },
        ]
    )
    graph = build_event_graphs(definition)["main"]

    assert event_precedes(graph, "event.a", "event.c")
    assert event_precedes(graph, "event.b", "event.c")
    assert not event_precedes(graph, "event.a", "event.b")
    assert events_comparable(graph, "event.a", "event.d")

    bounded = ValidRange.model_validate({"from": "event.a", "to": "event.d"})
    assert validity_range_contains_event(graph, bounded, "event.b")
    assert validity_range_contains_event(graph, bounded, "event.c")
    assert not validity_range_contains_event(graph, bounded, "event.d")

    ending_at_a = ValidRange.model_validate({"to": "event.a"})
    starting_at_b = ValidRange.model_validate({"from": "event.b"})
    assert not validity_ranges_overlap(graph, ending_at_a, starting_at_b)


def test_same_time_metadata_and_propagated_edges_are_declaration_order_independent() -> None:
    constraints = [
        {
            "id": "constraint.same-ab",
            "left": "event.a",
            "relation": "same_time",
            "right": "event.b",
        },
        {
            "id": "constraint.b-before-c",
            "left": "event.b",
            "relation": "before",
            "right": "event.c",
        },
    ]
    first = build_event_graphs(_definition(constraints))["main"]
    second = build_event_graphs(_definition(list(reversed(constraints))))["main"]

    assert first.graph == second.graph
    assert dict(first.nodes(data=True)) == dict(second.nodes(data=True))
    assert _edge_snapshot(first) == _edge_snapshot(second)
    assert first["event.a"]["event.c"]["derived_from"] == [
        ("event.b", "event.c")
    ]
    assert first["event.a"]["event.c"]["same_time_constraint_ids"] == [
        "constraint.same-ab"
    ]


def test_equal_numeric_points_form_a_same_time_class() -> None:
    definition = ProjectDefinition.model_validate(
        {
            "segments": [{"id": "seg.main"}],
            "worldlines": [{"id": "main", "route": ["seg.main"]}],
            "events": [
                {
                    "id": "event.a",
                    "segment": "seg.main",
                    "label": "A",
                    "time": {"kind": "exact", "at": 1},
                },
                {
                    "id": "event.b",
                    "segment": "seg.main",
                    "label": "B",
                    "time": {"kind": "exact", "at": 1},
                },
                {
                    "id": "event.c",
                    "segment": "seg.main",
                    "label": "C",
                    "time": {"kind": "exact", "at": 2},
                },
            ],
        }
    )
    graph = build_event_graphs(definition)["main"]

    assert graph.graph["numeric_same_time"] == [("event.a", "event.b")]
    assert event_precedes_or_same(graph, "event.a", "event.b")
    assert not event_precedes(graph, "event.a", "event.b")
    assert event_precedes(graph, "event.a", "event.c")
    assert event_precedes(graph, "event.b", "event.c")
