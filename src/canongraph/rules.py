from __future__ import annotations

import hashlib
import json
import unicodedata
from collections import defaultdict
from itertools import combinations
from typing import Any, Iterable

import networkx as nx

from .compiler import evidence_span_id
from .models import (
    AliasDefinition,
    ClaimDefinition,
    CompiledGraph,
    Diagnostic,
    EvidenceRef,
    EventDefinition,
)
from .temporal import event_precedes, event_precedes_or_same


SEVERITY_ORDER = {"error": 0, "warning": 1, "note": 2}


def run_rules(graph: CompiledGraph) -> list[Diagnostic]:
    """Run the deterministic v0 rule set and return stable, de-duplicated output."""

    diagnostics: list[Diagnostic] = []
    diagnostics.extend(_structure_rules(graph))
    diagnostics.extend(_temporal_cycle_rules(graph))
    diagnostics.extend(_single_value_rules(graph))
    diagnostics.extend(_death_rules(graph))
    diagnostics.extend(_destruction_rules(graph))
    diagnostics.extend(_branch_rules(graph))
    diagnostics.extend(_alias_rules(graph))
    diagnostics.extend(_evidence_rules(graph))

    unique: dict[str, Diagnostic] = {}
    for item in diagnostics:
        if not item.fingerprint:
            item.fingerprint = _fingerprint(item)
        unique.setdefault(item.fingerprint, item)
    return sorted(
        unique.values(),
        key=lambda item: (
            SEVERITY_ORDER[item.severity],
            item.code,
            item.worldline or "",
            tuple(item.claims),
            tuple(item.events),
            item.fingerprint,
        ),
    )


def _diagnostic(
    graph: CompiledGraph,
    code: str,
    severity: str,
    message: str,
    *,
    worldline: str | None = None,
    claims: Iterable[str] = (),
    events: Iterable[str] = (),
    owners: Iterable[Any] = (),
    evidence: Iterable[str] = (),
    proof: dict[str, Any] | None = None,
    suggestions: Iterable[str] = (),
) -> Diagnostic:
    evidence_ids = set(evidence)
    for owner in owners:
        evidence_ids.update(_evidence_ids(graph, owner))
    item = Diagnostic(
        code=code,
        severity=severity,  # type: ignore[arg-type]
        message=message,
        worldline=worldline,
        claims=sorted(set(claims)),
        events=sorted(set(events)),
        evidence=sorted(evidence_ids),
        proof=_json_value(proof or {}),
        suggestions=sorted(set(suggestions)),
    )
    item.fingerprint = _fingerprint(item)
    return item


def _fingerprint(item: Diagnostic) -> str:
    payload = {
        "code": item.code,
        "worldline": item.worldline,
        "claims": sorted(item.claims),
        "events": sorted(item.events),
        "evidence": sorted(item.evidence),
        "proof": _json_value(item.proof),
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _json_value(value.model_dump(mode="json", by_alias=True, exclude_none=True))
    if isinstance(value, dict):
        return {str(key): _json_value(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_value(item) for item in value]
    return value


def _json_values_equal(left: Any, right: Any) -> bool:
    """Compare values using JSON rather than Python's bool/number equality."""

    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left is right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return left == right
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, str) or isinstance(right, str):
        return isinstance(left, str) and isinstance(right, str) and left == right
    if isinstance(left, list) or isinstance(right, list):
        return (
            isinstance(left, list)
            and isinstance(right, list)
            and len(left) == len(right)
            and all(_json_values_equal(a, b) for a, b in zip(left, right))
        )
    if isinstance(left, dict) or isinstance(right, dict):
        return (
            isinstance(left, dict)
            and isinstance(right, dict)
            and set(left) == set(right)
            and all(_json_values_equal(left[key], right[key]) for key in left)
        )
    return type(left) is type(right) and left == right


def _evidence_ids(graph: CompiledGraph, owner: Any) -> list[str]:
    refs = getattr(owner, "evidence", ()) or ()
    result: list[str] = []
    for ref in refs:
        revision = graph.source_revisions.get(ref.source)
        revision_id = (
            revision.id
            if revision is not None
            else "missing." + hashlib.sha256(ref.source.encode("utf-8")).hexdigest()
        )
        exact_id = evidence_span_id(ref, revision_id)
        if exact_id in graph.evidence_spans:
            result.append(exact_id)
    return sorted(set(result))


def _structure_rules(graph: CompiledGraph) -> list[Diagnostic]:
    d = graph.definition
    diagnostics: list[Diagnostic] = []
    sources = {item.id: item for item in d.sources}
    segments = {item.id: item for item in d.segments}
    worldlines = {item.id: item for item in d.worldlines}
    entities = {item.id: item for item in d.entities}
    events = {item.id: item for item in d.events}
    predicates = {item.id: item for item in d.predicates}
    claims = {item.id: item for item in d.claims}

    def invalid(owner: Any, field: str, target: Any, kind: str) -> None:
        identifier = getattr(owner, "id", "project")
        diagnostics.append(
            _diagnostic(
                graph,
                "CG001_INVALID_REFERENCE",
                "error",
                f"{identifier} has unknown {kind} reference {target!r} in {field}.",
                claims=[identifier] if identifier in claims else [],
                events=[identifier] if identifier in events else [],
                owners=[owner],
                proof={"owner": identifier, "field": field, "target": target, "target_kind": kind},
            )
        )

    for segment in d.segments:
        if segment.parent and segment.parent not in segments:
            invalid(segment, "parent", segment.parent, "segment")
        if segment.boundary_event and segment.boundary_event not in events:
            invalid(segment, "boundary_event", segment.boundary_event, "event")
    for worldline in d.worldlines:
        for segment_id in worldline.route:
            if segment_id not in segments:
                invalid(worldline, "route", segment_id, "segment")
    for event in d.events:
        if event.segment not in segments:
            invalid(event, "segment", event.segment, "segment")
        if event.location and event.location not in entities:
            invalid(event, "location", event.location, "entity")
        for participant in event.participants:
            if participant.entity not in entities:
                invalid(event, "participants", participant.entity, "entity")
        for entity_id in event.uses:
            if entity_id not in entities:
                invalid(event, "uses", entity_id, "entity")
        for event_id in event.references:
            if event_id not in events:
                invalid(event, "references", event_id, "event")
    for claim in d.claims:
        if claim.subject not in entities:
            invalid(claim, "subject", claim.subject, "entity")
        if claim.predicate not in predicates:
            invalid(claim, "predicate", claim.predicate, "predicate")
        if claim.segment not in segments:
            invalid(claim, "segment", claim.segment, "segment")
        for field, event_id in (("valid.from", claim.valid.from_event), ("valid.to", claim.valid.to_event)):
            if event_id and event_id not in events:
                invalid(claim, field, event_id, "event")
        for claim_id in claim.supersedes:
            if claim_id not in claims:
                invalid(claim, "supersedes", claim_id, "claim")
        predicate = predicates.get(claim.predicate)
        subject = entities.get(claim.subject)
        if predicate is None:
            continue
        if subject is not None and predicate.subject_kinds and subject.kind not in predicate.subject_kinds:
            diagnostics.append(_type_diagnostic(graph, claim, "subject", subject.kind, predicate.subject_kinds))
        if predicate.value_type == "entity":
            value = entities.get(claim.value) if isinstance(claim.value, str) else None
            if value is None:
                invalid(claim, "value", claim.value, "entity")
            elif predicate.value_kinds and value.kind not in predicate.value_kinds:
                diagnostics.append(_type_diagnostic(graph, claim, "value", value.kind, predicate.value_kinds))
        elif predicate.value_type == "event" and (not isinstance(claim.value, str) or claim.value not in events):
            invalid(claim, "value", claim.value, "event")
        elif predicate.value_type == "enum" and not any(
            _json_values_equal(claim.value, candidate) for candidate in predicate.enum
        ):
            diagnostics.append(_type_diagnostic(graph, claim, "value", claim.value, predicate.enum))
        elif predicate.value_type == "number" and (isinstance(claim.value, bool) or not isinstance(claim.value, (int, float))):
            diagnostics.append(_type_diagnostic(graph, claim, "value", type(claim.value).__name__, ["number"]))
        elif predicate.value_type == "text" and not isinstance(claim.value, str):
            diagnostics.append(_type_diagnostic(graph, claim, "value", type(claim.value).__name__, ["text"]))
        elif predicate.value_type == "boolean" and not isinstance(claim.value, bool):
            diagnostics.append(_type_diagnostic(graph, claim, "value", type(claim.value).__name__, ["boolean"]))
    for constraint in d.temporal_constraints:
        if constraint.left not in events:
            invalid(constraint, "left", constraint.left, "event")
        if constraint.right not in events:
            invalid(constraint, "right", constraint.right, "event")
        if constraint.segment and constraint.segment not in segments:
            invalid(constraint, "segment", constraint.segment, "segment")
    for entity in d.entities:
        for alias in entity.aliases:
            if isinstance(alias, AliasDefinition):
                if alias.segment and alias.segment not in segments:
                    invalid(entity, "aliases.segment", alias.segment, "segment")
                for field, event_id in (("aliases.valid_from", alias.valid_from), ("aliases.valid_to", alias.valid_to)):
                    if event_id and event_id not in events:
                        invalid(entity, field, event_id, "event")
    # Keep otherwise-unused maps explicit: their creation also documents namespace validation.
    _ = sources, worldlines
    return diagnostics


def _type_diagnostic(
    graph: CompiledGraph,
    claim: ClaimDefinition,
    field: str,
    actual: Any,
    expected: Iterable[Any],
) -> Diagnostic:
    expected_values = sorted(map(str, expected))
    return _diagnostic(
        graph,
        "CG002_TYPE_MISMATCH",
        "error",
        f"{claim.id} has invalid {field} type/value {actual!r}; expected {', '.join(expected_values)}.",
        claims=[claim.id],
        owners=[claim],
        proof={"claim": claim.id, "field": field, "actual": actual, "expected": expected_values},
    )


def _temporal_cycle_rules(graph: CompiledGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    event_map = {event.id: event for event in graph.definition.events}
    claim_map = {claim.id: claim for claim in graph.definition.claims}
    constraint_map = {
        constraint.id: constraint
        for constraint in graph.definition.temporal_constraints
    }
    entity_map = {entity.id: entity for entity in graph.definition.entities}
    for worldline, event_graph in sorted(graph.event_graphs.items()):
        components = list(nx.strongly_connected_components(event_graph))
        for component in sorted(components, key=lambda values: tuple(sorted(values))):
            nodes = sorted(component)
            if len(nodes) == 1 and not event_graph.has_edge(nodes[0], nodes[0]):
                continue
            edges: list[list[str]] = []
            constraint_ids: set[str] = set()
            claim_ids: set[str] = set()
            alias_refs: set[tuple[str, str, str, str, str, str]] = set()
            causal_sources: set[str] = set()
            component_edges = sorted(
                event_graph.subgraph(component).edges(data=True),
                key=lambda item: (item[0], item[1]),
            )
            for left, right, edge in component_edges:
                edges.append([left, right])
                causal_sources.update(map(str, edge.get("sources", [])))
                constraint_ids.update(map(str, edge.get("constraint_ids", [])))
                constraint_ids.update(
                    map(str, edge.get("same_time_constraint_ids", []))
                )
                claim_ids.update(map(str, edge.get("claim_ids", [])))
                for alias_ref in edge.get("alias_refs", []):
                    if isinstance(alias_ref, tuple) and len(alias_ref) == 6:
                        alias_refs.add(alias_ref)
                    elif isinstance(alias_ref, list) and len(alias_ref) == 6:
                        alias_refs.add(tuple(map(str, alias_ref)))
            edges.sort()
            aliases = [
                {
                    "entity": entity_id,
                    "alias_index": int(index),
                    "value": value,
                    "segment": segment or None,
                    "valid_from": valid_from,
                    "valid_to": valid_to,
                }
                for entity_id, index, value, segment, valid_from, valid_to
                in sorted(alias_refs)
            ]
            causal_owners = [
                *[event_map[node] for node in nodes if node in event_map],
                *[
                    claim_map[identifier]
                    for identifier in sorted(claim_ids)
                    if identifier in claim_map
                ],
                *[
                    constraint_map[identifier]
                    for identifier in sorted(constraint_ids)
                    if identifier in constraint_map
                ],
                *[
                    entity_map[identifier]
                    for identifier in sorted({ref[0] for ref in alias_refs})
                    if identifier in entity_map
                ],
            ]
            diagnostics.append(
                _diagnostic(
                    graph,
                    "CG003_TEMPORAL_CYCLE",
                    "error",
                    f"Temporal precedence cycle in worldline {worldline}: {', '.join(nodes)}.",
                    worldline=worldline,
                    claims=sorted(claim_ids),
                    events=nodes,
                    owners=causal_owners,
                    proof={
                        "cycle_events": nodes,
                        "cycle_edges": edges,
                        "causal_sources": sorted(causal_sources),
                        "constraint_ids": sorted(constraint_ids),
                        "claim_ids": sorted(claim_ids),
                        "aliases": aliases,
                    },
                    suggestions=[
                        "Correct a causal validity range, same-time relation, numeric time, "
                        "or precedence constraint in the cycle."
                    ],
                )
            )
    return diagnostics


def _visible_claims(graph: CompiledGraph, worldline: str) -> list[ClaimDefinition]:
    route = set(next(item.route for item in graph.definition.worldlines if item.id == worldline))
    visible = [claim for claim in graph.definition.claims if claim.segment in route]
    visible_ids = {claim.id for claim in visible}
    superseded_ids = {
        target_id
        for claim in visible
        for target_id in claim.supersedes
        if target_id in visible_ids
    }
    return [claim for claim in visible if claim.id not in superseded_ids]


def _ranges_definitely_overlap(
    graph: CompiledGraph,
    worldline: str,
    left: ClaimDefinition,
    right: ClaimDefinition,
) -> bool:
    event_graph = graph.event_graphs.get(worldline)
    if event_graph is None:
        return False
    left_end, right_start = left.valid.to_event, right.valid.from_event
    right_end, left_start = right.valid.to_event, left.valid.from_event
    if left_end and right_start and event_precedes_or_same(event_graph, left_end, right_start):
        return False
    if right_end and left_start and event_precedes_or_same(event_graph, right_end, left_start):
        return False
    # With a partial order, failure to prove disjointness does not prove an
    # overlap.  Both cross-boundary comparisons must establish a non-empty
    # intersection; unbounded sides are definite by construction.
    left_starts_before_right_ends = (
        left_start is None
        or right_end is None
        or event_precedes(event_graph, left_start, right_end)
    )
    right_starts_before_left_ends = (
        right_start is None
        or left_end is None
        or event_precedes(event_graph, right_start, left_end)
    )
    return left_starts_before_right_ends and right_starts_before_left_ends


def _single_value_rules(graph: CompiledGraph) -> list[Diagnostic]:
    predicates = {item.id: item for item in graph.definition.predicates}
    diagnostics: list[Diagnostic] = []
    for worldline in sorted(graph.event_graphs):
        groups: dict[tuple[str, str], list[ClaimDefinition]] = defaultdict(list)
        for claim in _visible_claims(graph, worldline):
            predicate = predicates.get(claim.predicate)
            if predicate is not None and claim.assertion_mode == "fact":
                groups[(claim.subject, claim.predicate)].append(claim)
        for (subject, predicate), claims in sorted(groups.items()):
            predicate_definition = predicates[predicate]
            supports_single_value = (
                predicate_definition.cardinality == "one"
                and predicate_definition.temporal in {"state", "timeless"}
            )
            polarities = {claim.polarity for claim in claims}
            if not supports_single_value and polarities != {"positive", "negative"}:
                continue

            conflict_count = 0
            conflict_claim_ids: set[str] = set()
            reasons: set[str] = set()
            examples: list[dict[str, Any]] = []
            for left, right in combinations(sorted(claims, key=lambda item: item.id), 2):
                if not _ranges_definitely_overlap(graph, worldline, left, right):
                    continue
                equal_values = _json_values_equal(left.value, right.value)
                reason: str | None = None
                if left.polarity != right.polarity and equal_values:
                    reason = "polarity_contradiction"
                elif (
                    supports_single_value
                    and left.polarity == "positive"
                    and right.polarity == "positive"
                    and not equal_values
                ):
                    reason = "single_value_mismatch"
                if reason is None:
                    continue
                conflict_count += 1
                conflict_claim_ids.update((left.id, right.id))
                reasons.add(reason)
                if len(examples) < 20:
                    examples.append(
                        {
                            "left": left.id,
                            "right": right.id,
                            "reason": reason,
                        }
                    )
            if not conflict_count:
                continue
            involved = [
                claim
                for claim in sorted(claims, key=lambda item: item.id)
                if claim.id in conflict_claim_ids
            ]
            diagnostics.append(
                _diagnostic(
                    graph,
                    "CG004_SINGLE_VALUE_OVERLAP",
                    "error",
                    f"{subject} has {conflict_count} conflicting {predicate} claim pair(s) "
                    f"in worldline {worldline}.",
                    worldline=worldline,
                    claims=conflict_claim_ids,
                    owners=involved,
                    proof={
                        "subject": subject,
                        "predicate": predicate,
                        "conflict_count": conflict_count,
                        "reasons": sorted(reasons),
                        "claims": [
                            {
                                "claim": claim.id,
                                "value": claim.value,
                                "polarity": claim.polarity,
                            }
                            for claim in involved
                        ],
                        "examples": examples,
                        "interval_semantics": "[from,to)",
                    },
                )
            )
    return diagnostics


def _state_active_at_event(
    graph: CompiledGraph, worldline: str, claim: ClaimDefinition, event_id: str
) -> bool:
    event_graph = graph.event_graphs.get(worldline)
    if event_graph is None or event_id not in event_graph:
        return False
    start = claim.valid.from_event
    if start and not event_precedes(event_graph, start, event_id):
        return False
    end = claim.valid.to_event
    return not (end and event_precedes_or_same(event_graph, end, event_id))


def _death_rules(graph: CompiledGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    events = {item.id: item for item in graph.definition.events}
    inactive_roles = {"corpse", "body", "deceased", "victim", "mentioned", "reference"}
    for worldline, event_graph in sorted(graph.event_graphs.items()):
        visible_events = [events[node] for node in sorted(event_graph.nodes) if node in events]
        deaths = [
            claim
            for claim in _visible_claims(graph, worldline)
            if claim.assertion_mode == "fact"
            and claim.polarity == "positive"
            and claim.predicate == "life_status"
            and str(claim.value).casefold() == "dead"
        ]
        for death in sorted(deaths, key=lambda item: item.id):
            for event in visible_events:
                roles = [
                    participant.role
                    for participant in event.participants
                    if participant.entity == death.subject and participant.role.casefold() not in inactive_roles
                ]
                if not roles or not _state_active_at_event(graph, worldline, death, event.id):
                    continue
                diagnostics.append(
                    _diagnostic(
                        graph,
                        "CG005_ACTION_AFTER_DEATH",
                        "error",
                        f"{death.subject} participates in {event.id} after being declared dead.",
                        worldline=worldline,
                        claims=[death.id],
                        events=[event.id, death.valid.from_event] if death.valid.from_event else [event.id],
                        owners=[death, event],
                        proof={"entity": death.subject, "death_claim": death.id, "action_event": event.id, "roles": sorted(roles)},
                    )
                )
    return diagnostics


def _destruction_rules(graph: CompiledGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    events = {item.id: item for item in graph.definition.events}
    for worldline, event_graph in sorted(graph.event_graphs.items()):
        destructions = [
            claim
            for claim in _visible_claims(graph, worldline)
            if claim.assertion_mode == "fact"
            and claim.polarity == "positive"
            and claim.predicate == "object_status"
            and str(claim.value).casefold() == "destroyed"
        ]
        for destruction in sorted(destructions, key=lambda item: item.id):
            for event_id in sorted(event_graph.nodes):
                event = events.get(event_id)
                if event is None or destruction.subject not in event.uses:
                    continue
                if not _state_active_at_event(graph, worldline, destruction, event.id):
                    continue
                diagnostics.append(
                    _diagnostic(
                        graph,
                        "CG006_USE_AFTER_DESTRUCTION",
                        "error",
                        f"{destruction.subject} is used in {event.id} after it was destroyed.",
                        worldline=worldline,
                        claims=[destruction.id],
                        events=[event.id, destruction.valid.from_event] if destruction.valid.from_event else [event.id],
                        owners=[destruction, event],
                        proof={"entity": destruction.subject, "destruction_claim": destruction.id, "use_event": event.id},
                    )
                )
    return diagnostics


def _branch_rules(graph: CompiledGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    events = {item.id: item for item in graph.definition.events}
    claims = {item.id: item for item in graph.definition.claims}
    predicates = {item.id: item for item in graph.definition.predicates}
    routes = {item.id: set(item.route) for item in graph.definition.worldlines}

    # ``source_segment=None`` means that the owner is globally visible.  This
    # is used for unscoped aliases; an event anchor from only one branch would
    # otherwise leak into every route where that event is invisible.
    references: list[tuple[str | None, str, Any, str, Any]] = []
    for event in graph.definition.events:
        references.extend((event.segment, events[target].segment, event, "event", events[target]) for target in event.references if target in events)
    for claim in graph.definition.claims:
        predicate = predicates.get(claim.predicate)
        if predicate and predicate.value_type == "event" and isinstance(claim.value, str) and claim.value in events:
            references.append((claim.segment, events[claim.value].segment, claim, "claim-value", events[claim.value]))
        for target in claim.supersedes:
            if target in claims:
                references.append((claim.segment, claims[target].segment, claim, "supersedes", claims[target]))
        for target in (claim.valid.from_event, claim.valid.to_event):
            if target and target in events:
                references.append((claim.segment, events[target].segment, claim, "validity", events[target]))
    for segment in graph.definition.segments:
        target = segment.boundary_event
        if target and target in events:
            references.append(
                (segment.id, events[target].segment, segment, "boundary_event", events[target])
            )
    for entity in graph.definition.entities:
        for alias in entity.aliases:
            if not isinstance(alias, AliasDefinition):
                continue
            for field, target in (
                ("valid_from", alias.valid_from),
                ("valid_to", alias.valid_to),
            ):
                if target and target in events:
                    references.append(
                        (
                            alias.segment,
                            events[target].segment,
                            entity,
                            f"alias.{field}:{alias.value}",
                            events[target],
                        )
                    )
    for constraint in graph.definition.temporal_constraints:
        if constraint.segment is None:
            # A global constraint is meaningful only on a route where both
            # endpoints are visible.  If exactly one endpoint is visible, the
            # constraint crosses a branch boundary and must be diagnosed.
            left = events.get(constraint.left)
            right = events.get(constraint.right)
            if left is None or right is None:
                continue
            for worldline, route in sorted(routes.items()):
                left_visible = left.segment in route
                right_visible = right.segment in route
                if left_visible == right_visible:
                    continue
                visible, hidden = (left, right) if left_visible else (right, left)
                diagnostics.append(
                    _diagnostic(
                        graph,
                        "CG007_BRANCH_LEAK",
                        "error",
                        f"{constraint.id} relates {visible.id} to {hidden.id} from an invisible branch.",
                        worldline=worldline,
                        events=[left.id, right.id],
                        owners=[constraint, left, right],
                        proof={
                            "owner": constraint.id,
                            "owner_segment": None,
                            "relation": constraint.relation,
                            "visible_endpoint": visible.id,
                            "target": hidden.id,
                            "target_segment": hidden.segment,
                        },
                    )
                )
            continue
        for field, target in (("left", constraint.left), ("right", constraint.right)):
            if target in events:
                references.append(
                    (
                        constraint.segment,
                        events[target].segment,
                        constraint,
                        f"constraint.{field}:{constraint.relation}",
                        events[target],
                    )
                )
    for source_segment, target_segment, owner, relation, target in references:
        for worldline, route in sorted(routes.items()):
            if (source_segment is not None and source_segment not in route) or target_segment in route:
                continue
            owner_id, target_id = owner.id, target.id
            diagnostics.append(
                _diagnostic(
                    graph,
                    "CG007_BRANCH_LEAK",
                    "error",
                    f"{owner_id} in {source_segment or 'global'} references {target_id} from an invisible branch.",
                    worldline=worldline,
                    claims=[owner_id] if isinstance(owner, ClaimDefinition) else [],
                    events=[identifier for identifier in (owner_id, target_id) if identifier in events],
                    owners=[owner, target],
                    proof={"owner": owner_id, "owner_segment": source_segment, "relation": relation, "target": target_id, "target_segment": target_segment},
                )
            )
    return diagnostics


def _normalized_alias(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _alias_rules(graph: CompiledGraph) -> list[Diagnostic]:
    routes = {item.id: set(item.route) for item in graph.definition.worldlines}
    by_alias: dict[str, list[tuple[Any, str | None, str | None, str | None]]] = defaultdict(list)
    for entity in graph.definition.entities:
        by_alias[_normalized_alias(entity.name)].append((entity, None, None, None))
        for alias in entity.aliases:
            if isinstance(alias, str):
                by_alias[_normalized_alias(alias)].append((entity, None, None, None))
            else:
                by_alias[_normalized_alias(alias.value)].append((entity, alias.segment, alias.valid_from, alias.valid_to))
    diagnostics: list[Diagnostic] = []
    for normalized, entries in sorted(by_alias.items()):
        for left, right in combinations(entries, 2):
            left_entity, left_segment, left_from, left_to = left
            right_entity, right_segment, right_from, right_to = right
            if left_entity.id == right_entity.id:
                continue
            affected_worldlines: list[str] = []
            for worldline, route in sorted(routes.items()):
                if (left_segment and left_segment not in route) or (right_segment and right_segment not in route):
                    continue
                event_graph = graph.event_graphs.get(worldline)
                if event_graph is not None:
                    if left_to and right_from and event_precedes_or_same(event_graph, left_to, right_from):
                        continue
                    if right_to and left_from and event_precedes_or_same(event_graph, right_to, left_from):
                        continue
                affected_worldlines.append(worldline)
            if affected_worldlines:
                diagnostics.append(
                    _diagnostic(
                        graph,
                        "CG008_ALIAS_AMBIGUITY",
                        "warning",
                        f"Alias {normalized!r} identifies both {left_entity.id} and {right_entity.id}.",
                        worldline=affected_worldlines[0] if len(affected_worldlines) == 1 else None,
                        proof={
                            "alias": normalized,
                            "entities": sorted([left_entity.id, right_entity.id]),
                            "worldlines": affected_worldlines,
                        },
                        suggestions=["Scope the alias to a segment/time range or rename one alias."],
                    )
                )
    return diagnostics


def _evidence_rules(graph: CompiledGraph) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for owner in sorted(graph.definition.events, key=lambda item: item.id):
        if owner.evidence:
            continue
        diagnostics.append(
            _diagnostic(
                graph,
                "CG009_INVALID_EVIDENCE",
                "error",
                f"{owner.id} has no source evidence.",
                events=[owner.id],
                proof={"owner": owner.id, "reason": "missing_evidence"},
                suggestions=["Attach at least one exact EvidenceRef before accepting this item as Canon."],
            )
        )
    for owner in sorted(graph.definition.claims, key=lambda item: item.id):
        if any(ref.role == "supports" for ref in owner.evidence):
            continue
        reason = "missing_evidence" if not owner.evidence else "missing_supporting_evidence"
        message = (
            f"{owner.id} has no source evidence."
            if not owner.evidence
            else f"{owner.id} has no supporting source evidence."
        )
        diagnostics.append(
            _diagnostic(
                graph,
                "CG009_INVALID_EVIDENCE",
                "error",
                message,
                claims=[owner.id],
                owners=[owner],
                proof={"owner": owner.id, "reason": reason},
                suggestions=["Attach at least one exact EvidenceRef with role 'supports'."],
            )
        )
    owners: dict[str, list[Any]] = defaultdict(list)
    for owner in [*graph.definition.events, *graph.definition.claims, *graph.definition.temporal_constraints]:
        for span_id in _evidence_ids(graph, owner):
            owners[span_id].append(owner)
    for identifier, span in sorted(graph.evidence_spans.items()):
        if span.valid:
            continue
        related = owners.get(identifier, [])
        diagnostics.append(
            _diagnostic(
                graph,
                "CG009_INVALID_EVIDENCE",
                "error",
                f"Evidence {identifier} is invalid: {span.issue or 'unknown evidence error'}.",
                claims=[owner.id for owner in related if isinstance(owner, ClaimDefinition)],
                events=[owner.id for owner in related if isinstance(owner, EventDefinition)],
                evidence=[identifier],
                proof={"span": identifier, "source": span.source_id, "line_start": span.line_start, "line_end": span.line_end, "issue": span.issue},
            )
        )
    return diagnostics


__all__ = ["run_rules"]
