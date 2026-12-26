from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from .errors import CompilationError
from .loader import load_project_definition
from .models import (
    CompiledGraph,
    EvidenceRef,
    EvidenceSpan,
    ProjectDefinition,
    SourceDefinition,
    SourceRevision,
)
from .temporal import build_event_graphs, collect_event_times


_ID_SECTIONS = (
    "sources",
    "segments",
    "worldlines",
    "entities",
    "events",
    "predicates",
    "claims",
    "temporal_constraints",
)


def compile_project(root: Path) -> CompiledGraph:
    """Compile a local CanonGraph project into deterministic in-memory IR."""

    root = Path(root).expanduser().resolve()
    definition = load_project_definition(root)
    validate_continuity_routes(definition)
    validate_claim_supersedes(definition)
    source_revisions, source_lines = load_source_revisions(root, definition)
    evidence_spans = build_evidence_spans(definition, source_revisions, source_lines)
    event_graphs = build_event_graphs(definition)
    event_times = collect_event_times(definition)
    normalized = normalize_definition(definition, source_revisions, evidence_spans)
    build_hash = hashlib.sha256(canonical_json(normalized).encode("utf-8")).hexdigest()
    return CompiledGraph(
        root=root,
        definition=definition,
        normalized=normalized,
        build_hash=build_hash,
        source_revisions=source_revisions,
        evidence_spans=evidence_spans,
        event_graphs=event_graphs,
        event_times=event_times,
    )


def validate_continuity_routes(definition: ProjectDefinition) -> None:
    """Validate the segment forest and each named worldline's complete route."""

    segments = {segment.id: segment for segment in definition.segments}
    for segment in sorted(definition.segments, key=lambda item: item.id):
        if segment.parent is not None and segment.parent not in segments:
            raise CompilationError(
                f"Segment {segment.id!r} refers to unknown parent {segment.parent!r}"
            )

    # Detect cycles independently of whether a segment is used by a worldline.
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(identifier: str) -> None:
        status = state.get(identifier, 0)
        if status == 2:
            return
        if status == 1:
            start = stack.index(identifier)
            cycle = [*stack[start:], identifier]
            raise CompilationError(f"Segment parent cycle: {' -> '.join(cycle)}")
        state[identifier] = 1
        stack.append(identifier)
        parent = segments[identifier].parent
        if parent is not None:
            visit(parent)
        stack.pop()
        state[identifier] = 2

    for identifier in sorted(segments):
        visit(identifier)

    if not definition.worldlines:
        raise CompilationError("Project must define at least one worldline")

    covered_segments: set[str] = set()
    for worldline in sorted(definition.worldlines, key=lambda item: item.id):
        route = worldline.route
        duplicate = _first_duplicate(route)
        if duplicate is not None:
            raise CompilationError(
                f"Worldline {worldline.id!r} repeats segment {duplicate!r}"
            )
        for identifier in route:
            if identifier not in segments:
                raise CompilationError(
                    f"Worldline {worldline.id!r} refers to unknown segment {identifier!r}"
                )
        first = segments[route[0]]
        if first.parent is not None:
            raise CompilationError(
                f"Worldline {worldline.id!r} must start at a root segment; "
                f"{first.id!r} has parent {first.parent!r}"
            )
        for previous_id, identifier in zip(route, route[1:]):
            segment = segments[identifier]
            if segment.parent != previous_id:
                raise CompilationError(
                    f"Invalid route for worldline {worldline.id!r}: segment "
                    f"{identifier!r} has parent {segment.parent!r}, expected {previous_id!r}"
                )
        covered_segments.update(route)

    uncovered = sorted(set(segments) - covered_segments)
    if uncovered:
        raise CompilationError(
            "Segments are not covered by any worldline route: " + ", ".join(uncovered)
        )


def validate_claim_supersedes(definition: ProjectDefinition) -> None:
    """Validate correction links before they are used to select active claims."""

    claims = {claim.id: claim for claim in definition.claims}
    for claim in sorted(definition.claims, key=lambda item: item.id):
        for target_id in sorted(set(claim.supersedes)):
            if target_id == claim.id:
                raise CompilationError(f"Claim {claim.id!r} cannot supersede itself")
            target = claims.get(target_id)
            # Missing targets remain ordinary CG001 diagnostics.
            if target is None:
                continue
            if target.subject != claim.subject:
                raise CompilationError(
                    f"Claim {claim.id!r} cannot supersede {target_id!r}: "
                    "subjects differ"
                )
            if target.predicate != claim.predicate:
                raise CompilationError(
                    f"Claim {claim.id!r} cannot supersede {target_id!r}: "
                    "predicates differ"
                )

    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(identifier: str) -> None:
        status = state.get(identifier, 0)
        if status == 2:
            return
        if status == 1:
            start = stack.index(identifier)
            cycle = [*stack[start:], identifier]
            raise CompilationError(f"Claim supersedes cycle: {' -> '.join(cycle)}")
        state[identifier] = 1
        stack.append(identifier)
        for target_id in sorted(set(claims[identifier].supersedes)):
            if target_id in claims:
                visit(target_id)
        stack.pop()
        state[identifier] = 2

    for identifier in sorted(claims):
        visit(identifier)


def _first_duplicate(values: list[str]) -> str | None:
    seen: set[str] = set()
    for value in values:
        if value in seen:
            return value
        seen.add(value)
    return None


def resolve_source_path(root: Path, source: SourceDefinition) -> Path:
    """Resolve a declared source path without permitting project-root escape."""

    declared = Path(source.path)
    candidates = [root / declared]
    fallback = root / "sources" / declared
    if fallback != candidates[0]:
        candidates.append(fallback)

    resolved_root = root.resolve()
    safe_candidates: list[Path] = []
    for candidate in candidates:
        resolved = candidate.resolve()
        try:
            resolved.relative_to(resolved_root)
        except ValueError as exc:
            raise CompilationError(
                f"Source {source.id!r} path escapes project root: {source.path!r}"
            ) from exc
        safe_candidates.append(resolved)
        if resolved.is_file():
            return resolved

    rendered = ", ".join(str(path) for path in safe_candidates)
    raise CompilationError(
        f"Source {source.id!r} file does not exist (looked for {rendered})"
    )


def load_source_revisions(
    root: Path,
    definition: ProjectDefinition,
) -> tuple[dict[str, SourceRevision], dict[str, list[str]]]:
    """Read immutable source snapshots and return revisions keyed by source ID."""

    revisions: dict[str, SourceRevision] = {}
    lines_by_source: dict[str, list[str]] = {}
    for source in sorted(definition.sources, key=lambda item: item.id):
        path = resolve_source_path(root, source)
        try:
            content = path.read_bytes()
            # ``utf-8-sig`` accepts ordinary UTF-8 while hiding a leading BOM
            # from 1-based line/quote semantics.
            text = content.decode("utf-8-sig")
        except (OSError, UnicodeError) as exc:
            raise CompilationError(f"Could not read source {source.id!r} at {path}: {exc}") from exc
        digest = hashlib.sha256(content).hexdigest()
        revision_payload = f"{source.id}\0{digest}\0{source.edition or ''}"
        revision_id = "revision." + hashlib.sha256(
            revision_payload.encode("utf-8")
        ).hexdigest()
        lines = text.splitlines()
        revisions[source.id] = SourceRevision(
            id=revision_id,
            source_id=source.id,
            path=path.relative_to(root).as_posix(),
            content_sha256=digest,
            line_count=len(lines),
            edition=source.edition,
        )
        lines_by_source[source.id] = lines
    return revisions, lines_by_source


def iter_evidence_refs(definition: ProjectDefinition) -> Iterator[EvidenceRef]:
    """Yield every evidence reference in deterministic owner/ID order."""

    owners = [
        *sorted(definition.events, key=lambda item: item.id),
        *sorted(definition.claims, key=lambda item: item.id),
        *sorted(definition.temporal_constraints, key=lambda item: item.id),
    ]
    for owner in owners:
        yield from owner.evidence


def evidence_span_id(ref: EvidenceRef, source_revision_id: str) -> str:
    """Return the stable identity of a source revision's selected lines/quote."""

    line_end = ref.line_end if ref.line_end is not None else ref.line_start
    payload = {
        "source": ref.source,
        "source_revision_id": source_revision_id,
        "line_start": ref.line_start,
        "line_end": line_end,
        "quote": ref.quote,
    }
    return "span." + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def build_evidence_spans(
    definition: ProjectDefinition,
    source_revisions: dict[str, SourceRevision],
    lines_by_source: dict[str, list[str]],
) -> dict[str, EvidenceSpan]:
    """Resolve 1-based inclusive evidence references into immutable spans.

    Invalid ranges, unknown sources and stale quotes remain represented with
    ``valid=False`` so the deterministic rule layer can produce diagnostics.
    """

    spans: dict[str, EvidenceSpan] = {}
    for ref in iter_evidence_refs(definition):
        line_end = ref.line_end if ref.line_end is not None else ref.line_start
        revision = source_revisions.get(ref.source)
        if revision is None:
            revision_id = "missing." + hashlib.sha256(ref.source.encode("utf-8")).hexdigest()
            span_id = evidence_span_id(ref, revision_id)
            spans.setdefault(
                span_id,
                EvidenceSpan(
                    id=span_id,
                    source_revision_id=revision_id,
                    source_id=ref.source,
                    line_start=ref.line_start,
                    line_end=line_end,
                    text="",
                    quote_sha256=hashlib.sha256(b"").hexdigest(),
                    valid=False,
                    issue=f"unknown source {ref.source!r}",
                ),
            )
            continue

        lines = lines_by_source[ref.source]
        issue: str | None = None
        if ref.line_start > len(lines) or line_end > len(lines):
            text = ""
            issue = (
                f"line range {ref.line_start}-{line_end} is outside source "
                f"with {len(lines)} lines"
            )
        else:
            text = "\n".join(lines[ref.line_start - 1 : line_end])
            if ref.quote is not None:
                expected_quote = _normalize_quote(ref.quote)
                selected_text = _normalize_quote(text)
                if expected_quote != selected_text:
                    issue = "quote does not match selected source lines"

        span_id = evidence_span_id(ref, revision.id)
        spans.setdefault(
            span_id,
            EvidenceSpan(
                id=span_id,
                source_revision_id=revision.id,
                source_id=ref.source,
                line_start=ref.line_start,
                line_end=line_end,
                text=text,
                quote_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                valid=issue is None,
                issue=issue,
            ),
        )
    return dict(sorted(spans.items()))


def _normalize_quote(value: str) -> str:
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in normalized.split("\n")).strip()


def normalize_definition(
    definition: ProjectDefinition,
    source_revisions: dict[str, SourceRevision] | None = None,
    evidence_spans: dict[str, EvidenceSpan] | None = None,
) -> dict[str, Any]:
    """Create canonical JSON-compatible IR with ID-addressed lists sorted."""

    value = definition.model_dump(mode="json", by_alias=True, exclude_none=True)
    for section in _ID_SECTIONS:
        items = value.get(section, [])
        items.sort(key=lambda item: item["id"])

    if source_revisions is not None:
        value["source_revisions"] = [
            revision.model_dump(mode="json", exclude_none=True)
            for _, revision in sorted(source_revisions.items())
        ]
    if evidence_spans is not None:
        value["evidence_spans"] = [
            span.model_dump(mode="json", exclude_none=True)
            for _, span in sorted(evidence_spans.items())
        ]
    return _ordered_json_value(value)


def _ordered_json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _ordered_json_value(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_ordered_json_value(item) for item in value]
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


__all__ = [
    "build_evidence_spans",
    "canonical_json",
    "compile_project",
    "evidence_span_id",
    "iter_evidence_refs",
    "load_source_revisions",
    "normalize_definition",
    "resolve_source_path",
    "validate_claim_supersedes",
    "validate_continuity_routes",
]
