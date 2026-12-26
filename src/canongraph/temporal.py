from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Literal

import networkx as nx

from .models import (
    AliasDefinition,
    EventDefinition,
    ProjectDefinition,
    TimeExpression,
    ValidRange,
)


TimeRelation = Literal["before", "after", "same_time", "overlaps", "unknown"]


@dataclass(frozen=True, order=True)
class TimeBounds:
    """Closed bounds for an event's possibly imprecise story time."""

    lower: float
    upper: float

    def __post_init__(self) -> None:
        if self.lower > self.upper:
            raise ValueError("time lower must not exceed upper")

    @property
    def is_point(self) -> bool:
        return self.lower == self.upper


def time_bounds(value: TimeExpression | EventDefinition) -> TimeBounds | None:
    """Convert an exact, ordinal or range time to comparable numeric bounds."""

    expression = value.time if isinstance(value, EventDefinition) else value
    if expression.kind in {"exact", "ordinal"} and expression.at is not None:
        number = float(expression.at)
        return TimeBounds(number, number)
    if (
        expression.kind == "range"
        and expression.lower is not None
        and expression.upper is not None
    ):
        return TimeBounds(float(expression.lower), float(expression.upper))
    return None


def numeric_time(value: TimeExpression | EventDefinition) -> float | None:
    """Return a single numeric time when an expression represents one point."""

    bounds = time_bounds(value)
    if bounds is None or not bounds.is_point:
        return None
    return bounds.lower


def compare_time_expressions(
    left: TimeExpression | EventDefinition,
    right: TimeExpression | EventDefinition,
) -> TimeRelation:
    """Compare two numeric story-time expressions conservatively.

    Ranges are closed uncertainty intervals: they are ordered only when one is
    entirely earlier than the other. Intersecting non-point ranges overlap.
    """

    left_bounds = time_bounds(left)
    right_bounds = time_bounds(right)
    if left_bounds is None or right_bounds is None:
        return "unknown"
    if left_bounds.upper < right_bounds.lower:
        return "before"
    if right_bounds.upper < left_bounds.lower:
        return "after"
    if left_bounds.is_point and right_bounds.is_point:
        return "same_time"
    return "overlaps"


def build_event_graphs(definition: ProjectDefinition) -> dict[str, nx.DiGraph]:
    """Build one deterministic event precedence graph per worldline.

    Edges always point from earlier to later. Numeric times contribute an edge
    only when their closed bounds prove strict precedence. Explicit ``before``
    and ``after`` constraints add directed edges. ``same_time`` constraints
    form equivalence classes: they do not add edges themselves, but strict
    precedence is propagated to every member of the classes at each endpoint.
    ``overlaps`` constraints are retained as graph metadata.
    """

    constraints = sorted(definition.temporal_constraints, key=lambda item: item.id)
    result: dict[str, nx.DiGraph] = {}

    for worldline in sorted(definition.worldlines, key=lambda item: item.id):
        route = tuple(worldline.route)
        visible_segments = frozenset(route)
        visible_events = sorted(
            (event for event in definition.events if event.segment in visible_segments),
            key=lambda item: item.id,
        )
        graph = nx.DiGraph(
            worldline=worldline.id,
            route=route,
            visible_segments=visible_segments,
            same_time=[],
            numeric_same_time=[],
            same_time_classes=[],
            same_time_representatives={},
            overlaps=[],
            skipped_constraints=[],
        )
        same_time_pairs: list[tuple[str, str]] = []
        same_time_constraint_ids: dict[tuple[str, str], list[str]] = {}

        for event in visible_events:
            bounds = time_bounds(event)
            graph.add_node(
                event.id,
                segment=event.segment,
                time_kind=event.time.kind,
                time_bounds=None if bounds is None else (bounds.lower, bounds.upper),
            )

        _add_numeric_time_relations(graph, visible_events, same_time_pairs)

        for constraint in constraints:
            if constraint.segment is not None and constraint.segment not in visible_segments:
                continue
            if constraint.left not in graph or constraint.right not in graph:
                graph.graph["skipped_constraints"].append(constraint.id)
                continue
            if constraint.relation == "before":
                _add_precedence_edge(
                    graph,
                    constraint.left,
                    constraint.right,
                    source="constraint",
                    constraint_id=constraint.id,
                )
            elif constraint.relation == "after":
                _add_precedence_edge(
                    graph,
                    constraint.right,
                    constraint.left,
                    source="constraint",
                    constraint_id=constraint.id,
                )
            elif constraint.relation == "same_time":
                graph.graph["same_time"].append(
                    (constraint.left, constraint.right, constraint.id)
                )
                pair = _canonical_pair(constraint.left, constraint.right)
                same_time_pairs.append(pair)
                same_time_constraint_ids.setdefault(pair, []).append(constraint.id)
            else:
                graph.graph["overlaps"].append(
                    (constraint.left, constraint.right, constraint.id)
                )

        # A non-empty half-open validity range implies strict ``from < to``.
        # Materializing that order makes reversed ranges and same-time empty
        # ranges ordinary temporal cycles, with their authoring owner retained
        # on the edge for proof/evidence reconstruction.
        for claim in sorted(definition.claims, key=lambda item: item.id):
            start = claim.valid.from_event
            end = claim.valid.to_event
            if (
                claim.segment in visible_segments
                and start is not None
                and end is not None
                and start in graph
                and end in graph
            ):
                _add_precedence_edge(
                    graph,
                    start,
                    end,
                    source="claim_validity",
                    claim_id=claim.id,
                )

        for entity in sorted(definition.entities, key=lambda item: item.id):
            for index, alias in enumerate(entity.aliases):
                if not isinstance(alias, AliasDefinition):
                    continue
                start = alias.valid_from
                end = alias.valid_to
                if (
                    start is None
                    or end is None
                    or (alias.segment is not None and alias.segment not in visible_segments)
                    or start not in graph
                    or end not in graph
                ):
                    continue
                alias_ref = (
                    entity.id,
                    str(index),
                    alias.value,
                    alias.segment or "",
                    start,
                    end,
                )
                _add_precedence_edge(
                    graph,
                    start,
                    end,
                    source="alias_validity",
                    alias_ref=alias_ref,
                )

        # Make metadata independent of input declaration ordering.
        graph.graph["same_time"].sort()
        graph.graph["numeric_same_time"] = sorted(
            set(graph.graph["numeric_same_time"])
        )
        graph.graph["overlaps"].sort()
        graph.graph["skipped_constraints"].sort()
        _index_and_propagate_same_time(
            graph,
            same_time_pairs,
            same_time_constraint_ids,
        )
        result[worldline.id] = graph
    return result


def _add_numeric_time_relations(
    graph: nx.DiGraph,
    visible_events: list[EventDefinition],
    same_time_pairs: list[tuple[str, str]],
) -> None:
    """Add a sparse graph representation of provable numeric ordering.

    Point times form ordered groups.  Equality inside a group is represented
    by a deterministic star, and only adjacent groups receive precedence
    edges; reachability retains the complete strict order without materializing
    its transitive closure.  Unknown times do no pair work at all.  Non-point
    ranges retain the conservative closed-interval comparison semantics.
    """

    point_events: dict[float, list[str]] = {}
    range_events: list[tuple[str, TimeBounds]] = []
    for event in visible_events:
        bounds = time_bounds(event)
        if bounds is None:
            continue
        if bounds.is_point:
            point_events.setdefault(bounds.lower, []).append(event.id)
        else:
            range_events.append((event.id, bounds))

    point_groups = [
        (value, sorted(identifiers))
        for value, identifiers in sorted(point_events.items())
    ]
    point_values = [value for value, _ in point_groups]
    point_representatives = [identifiers[0] for _, identifiers in point_groups]

    for _, identifiers in point_groups:
        representative = identifiers[0]
        for identifier in identifiers[1:]:
            pair = _canonical_pair(representative, identifier)
            same_time_pairs.append(pair)
            graph.graph["numeric_same_time"].append(pair)

    for index in range(len(point_representatives) - 1):
        _add_precedence_edge(
            graph,
            point_representatives[index],
            point_representatives[index + 1],
            source="numeric",
        )

    # A range needs only one bridge to the nearest point group on each
    # provably ordered side.  The adjacent point chain supplies the remaining
    # reachability that the former all-pairs representation materialized.
    for event_id, bounds in range_events:
        earlier_index = bisect_left(point_values, bounds.lower) - 1
        if earlier_index >= 0:
            _add_precedence_edge(
                graph,
                point_representatives[earlier_index],
                event_id,
                source="numeric",
            )
        later_index = bisect_right(point_values, bounds.upper)
        if later_index < len(point_representatives):
            _add_precedence_edge(
                graph,
                event_id,
                point_representatives[later_index],
                source="numeric",
            )

    # Closed non-point ranges may overlap, so retain their conservative pair
    # comparison.  Index arithmetic avoids the quadratic temporary slicing of
    # the previous implementation.
    for left_index in range(len(range_events)):
        left_id, left_bounds = range_events[left_index]
        for right_index in range(left_index + 1, len(range_events)):
            right_id, right_bounds = range_events[right_index]
            if left_bounds.upper < right_bounds.lower:
                _add_precedence_edge(
                    graph,
                    left_id,
                    right_id,
                    source="numeric",
                )
            elif right_bounds.upper < left_bounds.lower:
                _add_precedence_edge(
                    graph,
                    right_id,
                    left_id,
                    source="numeric",
                )


def _canonical_pair(left: str, right: str) -> tuple[str, str]:
    return (left, right) if left <= right else (right, left)


def _index_and_propagate_same_time(
    graph: nx.DiGraph,
    pairs: list[tuple[str, str]],
    constraint_ids_by_pair: dict[tuple[str, str], list[str]],
) -> None:
    """Index equality classes and close strict order over their members.

    Equality remains metadata rather than graph edges, so equality alone is
    acyclic. A snapshot of direct strict edges is then expanded across the
    endpoint classes. This makes contradictions involving an equality chain
    visible to ordinary strongly-connected-component cycle detection.
    """

    parent = {node: node for node in sorted(graph.nodes)}

    def find(node: str) -> str:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        # Always choose the lexicographically smaller root. Apart from making
        # lookups cheap, this keeps representatives stable across input order.
        first, second = sorted((left_root, right_root))
        parent[second] = first

    for left, right in sorted(set(pairs)):
        if left in parent and right in parent:
            union(left, right)

    members_by_root: dict[str, list[str]] = {}
    for node in sorted(parent):
        members_by_root.setdefault(find(node), []).append(node)
    classes = sorted(tuple(members) for members in members_by_root.values())
    representatives = {
        member: members[0]
        for members in classes
        for member in members
    }
    graph.graph["same_time_classes"] = [
        members for members in classes if len(members) > 1
    ]
    graph.graph["same_time_representatives"] = {
        node: representatives[node] for node in sorted(representatives)
    }
    for node in sorted(graph.nodes):
        graph.nodes[node]["same_time_representative"] = representatives[node]

    constraint_ids_by_root: dict[str, set[str]] = {}
    for pair, identifiers in sorted(constraint_ids_by_pair.items()):
        left, right = pair
        if left not in representatives or right not in representatives:
            continue
        root = representatives[left]
        constraint_ids_by_root.setdefault(root, set()).update(identifiers)

    direct_edges = [
        (left, right, dict(data))
        for left, right, data in sorted(
            graph.edges(data=True), key=lambda item: (item[0], item[1])
        )
    ]
    for earlier, later, data in direct_edges:
        earlier_root = representatives[earlier]
        later_root = representatives[later]
        earlier_members = members_by_root[earlier_root]
        later_members = members_by_root[later_root]
        supporting_same_time = sorted(
            constraint_ids_by_root.get(earlier_root, set())
            | constraint_ids_by_root.get(later_root, set())
        )
        # A representative-to-representative edge plus one spoke per endpoint
        # preserves class-level reachability.  If opposite strict paths exist,
        # the two stars also bring every equality-class member into the same
        # strongly connected component, retaining cycle diagnostics without a
        # Cartesian product of class members.
        propagated_edges = {
            (earlier_root, later_root),
            *((member, later_root) for member in earlier_members),
            *((earlier_root, member) for member in later_members),
        }
        for equivalent_earlier, equivalent_later in sorted(propagated_edges):
            if (equivalent_earlier, equivalent_later) == (earlier, later):
                continue
            _add_propagated_precedence_edge(
                graph,
                equivalent_earlier,
                equivalent_later,
                data,
                derived_from=(earlier, later),
                same_time_constraint_ids=supporting_same_time,
            )


def _add_propagated_precedence_edge(
    graph: nx.DiGraph,
    earlier: str,
    later: str,
    direct_data: dict[str, object],
    *,
    derived_from: tuple[str, str],
    same_time_constraint_ids: list[str],
) -> None:
    existing = graph.get_edge_data(earlier, later)
    if existing is None:
        graph.add_edge(
            earlier,
            later,
            relation="before",
            sources=[],
            constraint_ids=[],
        )
        existing = graph.get_edge_data(earlier, later)
        assert existing is not None

    for key in ("sources", "constraint_ids", "claim_ids", "alias_refs"):
        values = existing.setdefault(key, [])
        assert isinstance(values, list)
        incoming = direct_data.get(key, [])
        assert isinstance(incoming, list)
        values[:] = sorted(set(values) | set(incoming))

    derived = existing.setdefault("derived_from", [])
    assert isinstance(derived, list)
    if derived_from not in derived:
        derived.append(derived_from)
        derived.sort()

    supporting = existing.setdefault("same_time_constraint_ids", [])
    assert isinstance(supporting, list)
    supporting[:] = sorted(set(supporting) | set(same_time_constraint_ids))


def _add_precedence_edge(
    graph: nx.DiGraph,
    earlier: str,
    later: str,
    *,
    source: str,
    constraint_id: str | None = None,
    claim_id: str | None = None,
    alias_ref: tuple[str, str, str, str, str, str] | None = None,
) -> None:
    existing = graph.get_edge_data(earlier, later)
    if existing is None:
        graph.add_edge(
            earlier,
            later,
            relation="before",
            sources=[source],
            constraint_ids=[] if constraint_id is None else [constraint_id],
            claim_ids=[] if claim_id is None else [claim_id],
            alias_refs=[] if alias_ref is None else [alias_ref],
        )
        return
    sources: list[str] = existing.setdefault("sources", [])
    if source not in sources:
        sources.append(source)
        sources.sort()
    if constraint_id is not None:
        constraint_ids: list[str] = existing.setdefault("constraint_ids", [])
        if constraint_id not in constraint_ids:
            constraint_ids.append(constraint_id)
            constraint_ids.sort()
    if claim_id is not None:
        claim_ids: list[str] = existing.setdefault("claim_ids", [])
        if claim_id not in claim_ids:
            claim_ids.append(claim_id)
            claim_ids.sort()
    if alias_ref is not None:
        alias_refs: list[tuple[str, str, str, str, str, str]] = existing.setdefault(
            "alias_refs", []
        )
        if alias_ref not in alias_refs:
            alias_refs.append(alias_ref)
            alias_refs.sort()


def event_precedes(graph: nx.DiGraph, left: str, right: str) -> bool:
    """Return whether the graph proves that ``left`` strictly precedes ``right``."""

    if left == right or left not in graph or right not in graph:
        return False
    if _events_same_time(graph, left, right):
        return False
    if nx.has_path(graph, left, right):
        return True

    # Sparse class propagation guarantees a representative-level path rather
    # than materializing every member-to-member edge.  Keep the direct query
    # first for compatibility with caller-constructed NetworkX graphs.
    representatives = graph.graph.get("same_time_representatives")
    if not isinstance(representatives, dict):
        return False
    left_representative = representatives.get(left, left)
    right_representative = representatives.get(right, right)
    if left_representative == right_representative:
        return False
    return nx.has_path(graph, left_representative, right_representative)


def event_precedes_or_same(graph: nx.DiGraph, left: str, right: str) -> bool:
    if left not in graph or right not in graph:
        return False
    if _events_same_time(graph, left, right):
        return True
    return event_precedes(graph, left, right)


def events_comparable(graph: nx.DiGraph, left: str, right: str) -> bool:
    if left not in graph or right not in graph:
        return False
    return (
        _events_same_time(graph, left, right)
        or event_precedes(graph, left, right)
        or event_precedes(graph, right, left)
    )


def _events_same_time(graph: nx.DiGraph, left: str, right: str) -> bool:
    if left not in graph or right not in graph:
        return False
    if left == right:
        return True

    representatives = graph.graph.get("same_time_representatives")
    if (
        isinstance(representatives, dict)
        and left in representatives
        and right in representatives
    ):
        return representatives.get(left) == representatives.get(right)

    # Compatibility for graphs built outside ``build_event_graphs``: consume
    # either the materialized classes or the original equality constraints.
    for members in graph.graph.get("same_time_classes", []):
        if left in members and right in members:
            return True

    parent: dict[str, str] = {node: node for node in graph.nodes}

    def find(node: str) -> str:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(first: str, second: str) -> None:
        first_root = find(first)
        second_root = find(second)
        if first_root != second_root:
            parent[second_root] = first_root

    relations = [
        *graph.graph.get("same_time", []),
        *graph.graph.get("numeric_same_time", []),
    ]
    for relation in relations:
        if len(relation) < 2:
            continue
        first, second = relation[0], relation[1]
        if first in parent and second in parent:
            union(first, second)
    return find(left) == find(right)


def half_open_intervals_overlap(
    left_start: float | None,
    left_end: float | None,
    right_start: float | None,
    right_end: float | None,
) -> bool:
    """Test overlap of numeric ``[start, end)`` intervals; ``None`` is unbounded."""

    left_lower = float("-inf") if left_start is None else left_start
    left_upper = float("inf") if left_end is None else left_end
    right_lower = float("-inf") if right_start is None else right_start
    right_upper = float("inf") if right_end is None else right_end
    return max(left_lower, right_lower) < min(left_upper, right_upper)


def validity_ranges_overlap(
    graph: nx.DiGraph,
    left: ValidRange,
    right: ValidRange,
) -> bool:
    """Conservatively test whether two event-anchored ``[from, to)`` ranges may overlap.

    A ``False`` result is returned only when the precedence graph proves that
    one range ends at or before the other begins. Incomparable anchors may
    overlap and therefore return ``True``.
    """

    if _range_ends_before_start(graph, left.to_event, right.from_event):
        return False
    if _range_ends_before_start(graph, right.to_event, left.from_event):
        return False
    return True


def _range_ends_before_start(
    graph: nx.DiGraph,
    end: str | None,
    start: str | None,
) -> bool:
    if end is None or start is None:
        return False
    return event_precedes_or_same(graph, end, start)


def validity_range_contains_event(
    graph: nx.DiGraph,
    value: ValidRange,
    event_id: str,
) -> bool:
    """Return whether graph order proves an event lies in ``[from, to)``."""

    if event_id not in graph:
        return False
    starts_before = value.from_event is None or event_precedes_or_same(
        graph, value.from_event, event_id
    )
    ends_after = value.to_event is None or event_precedes(graph, event_id, value.to_event)
    return starts_before and ends_after


def collect_event_times(definition: ProjectDefinition) -> dict[str, float]:
    """Collect globally-addressed point times for rule implementations."""

    result: dict[str, float] = {}
    for event in sorted(definition.events, key=lambda item: item.id):
        value = numeric_time(event)
        if value is not None:
            result[event.id] = value
    return result


__all__ = [
    "TimeBounds",
    "TimeRelation",
    "build_event_graphs",
    "collect_event_times",
    "compare_time_expressions",
    "event_precedes",
    "event_precedes_or_same",
    "events_comparable",
    "half_open_intervals_overlap",
    "numeric_time",
    "time_bounds",
    "validity_range_contains_event",
    "validity_ranges_overlap",
]
