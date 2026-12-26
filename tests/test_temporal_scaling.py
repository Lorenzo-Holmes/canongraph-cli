from __future__ import annotations

from typing import Literal

import pytest

import canongraph.temporal as temporal
from canongraph.models import ProjectDefinition
from canongraph.temporal import (
    build_event_graphs,
    event_precedes,
    event_precedes_or_same,
)


def _definition(
    count: int,
    *,
    exact_at: float | Literal["index"] | None = None,
) -> ProjectDefinition:
    events = []
    for index in range(count):
        event: dict[str, object] = {
            "id": f"event.{index:05d}",
            "segment": "seg.main",
            "label": f"Event {index}",
        }
        if exact_at is not None:
            event["time"] = {
                "kind": "exact",
                "at": index if exact_at == "index" else exact_at,
            }
        events.append(event)
    return ProjectDefinition.model_validate(
        {
            "segments": [{"id": "seg.main"}],
            "worldlines": [{"id": "main", "route": ["seg.main"]}],
            "events": events,
        }
    )


@pytest.mark.parametrize("count", [1_000, 10_000])
def test_unknown_times_do_not_enter_numeric_pair_comparison(
    count: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_pair_comparison(*_args: object) -> str:
        raise AssertionError("unknown events must not enter a pairwise time scan")

    monkeypatch.setattr(temporal, "compare_time_expressions", unexpected_pair_comparison)
    graph = build_event_graphs(_definition(count))["main"]

    assert graph.number_of_nodes() == count
    assert graph.number_of_edges() == 0
    assert graph.graph["numeric_same_time"] == []
    assert graph.graph["same_time_classes"] == []
    assert len(graph.graph["same_time_representatives"]) == count


def test_distinct_exact_times_use_a_sparse_adjacent_chain() -> None:
    count = 1_000
    graph = build_event_graphs(_definition(count, exact_at="index"))["main"]

    assert graph.number_of_edges() == count - 1
    assert graph.graph["numeric_same_time"] == []
    assert graph.graph["same_time_classes"] == []
    assert event_precedes(graph, "event.00000", "event.00999")
    assert not event_precedes(graph, "event.00999", "event.00000")


def test_equal_exact_times_use_star_equality_metadata() -> None:
    count = 1_000
    graph = build_event_graphs(_definition(count, exact_at=7))["main"]

    assert graph.number_of_edges() == 0
    assert len(graph.graph["numeric_same_time"]) == count - 1
    assert len(graph.graph["same_time_classes"]) == 1
    assert len(graph.graph["same_time_classes"][0]) == count
    assert len(graph.graph["same_time_representatives"]) == count
    assert event_precedes_or_same(graph, "event.00000", "event.00999")
    assert not event_precedes(graph, "event.00000", "event.00999")


def test_large_adjacent_point_groups_do_not_expand_a_class_cartesian_product() -> None:
    count = 1_000
    definition = ProjectDefinition.model_validate(
        {
            "segments": [{"id": "seg.main"}],
            "worldlines": [{"id": "main", "route": ["seg.main"]}],
            "events": [
                {
                    "id": f"event.{index:05d}",
                    "segment": "seg.main",
                    "label": f"Event {index}",
                    "time": {"kind": "exact", "at": index // 500},
                }
                for index in range(count)
            ],
        }
    )
    graph = build_event_graphs(definition)["main"]

    assert graph.number_of_edges() == count - 1
    assert len(graph.graph["numeric_same_time"]) == count - 2
    assert [len(group) for group in graph.graph["same_time_classes"]] == [500, 500]
    assert event_precedes(graph, "event.00499", "event.00999")


def test_ranges_keep_closed_interval_order_with_sparse_point_bridges() -> None:
    definition = ProjectDefinition.model_validate(
        {
            "segments": [{"id": "seg.main"}],
            "worldlines": [{"id": "main", "route": ["seg.main"]}],
            "events": [
                {
                    "id": f"event.point-{index}",
                    "segment": "seg.main",
                    "label": f"Point {index}",
                    "time": {"kind": "exact", "at": index},
                }
                for index in range(4)
            ]
            + [
                {
                    "id": "event.range-middle",
                    "segment": "seg.main",
                    "label": "Middle range",
                    "time": {"kind": "range", "lower": 1.5, "upper": 2.5},
                },
                {
                    "id": "event.range-late",
                    "segment": "seg.main",
                    "label": "Late range",
                    "time": {"kind": "range", "lower": 4, "upper": 5},
                },
            ],
        }
    )
    graph = build_event_graphs(definition)["main"]

    assert event_precedes(graph, "event.point-0", "event.range-middle")
    assert event_precedes(graph, "event.point-1", "event.range-middle")
    assert not event_precedes(graph, "event.point-2", "event.range-middle")
    assert not event_precedes(graph, "event.range-middle", "event.point-2")
    assert event_precedes(graph, "event.range-middle", "event.point-3")
    assert event_precedes(graph, "event.range-middle", "event.range-late")
