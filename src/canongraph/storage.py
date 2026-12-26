from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import CompiledGraph
from .version import __version__


SQLITE_SCHEMA_VERSION = "canongraph/sqlite-v2"


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def write_sqlite(graph: CompiledGraph, path: Path) -> Path:
    """Materialize a disposable, local-first query index for one immutable build."""

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE source_revision (
                id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                path TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                line_count INTEGER NOT NULL,
                edition TEXT
            );
            CREATE TABLE evidence_span (
                id TEXT PRIMARY KEY,
                source_revision_id TEXT NOT NULL,
                source_id TEXT NOT NULL,
                line_start INTEGER NOT NULL,
                line_end INTEGER NOT NULL,
                text TEXT NOT NULL,
                quote_sha256 TEXT NOT NULL,
                valid INTEGER NOT NULL,
                issue TEXT
            );
            CREATE TABLE entity (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT
            );
            CREATE TABLE alias (
                entity_id TEXT NOT NULL,
                value TEXT NOT NULL,
                segment TEXT,
                valid_from TEXT,
                valid_to TEXT
            );
            CREATE TABLE segment (
                id TEXT PRIMARY KEY,
                parent TEXT,
                edge TEXT NOT NULL,
                boundary_event TEXT,
                label TEXT
            );
            CREATE TABLE worldline (
                id TEXT PRIMARY KEY,
                label TEXT
            );
            CREATE TABLE worldline_segment (
                worldline_id TEXT NOT NULL,
                segment_id TEXT NOT NULL,
                ordinal INTEGER NOT NULL,
                PRIMARY KEY (worldline_id, ordinal)
            );
            CREATE TABLE event (
                id TEXT PRIMARY KEY,
                segment TEXT NOT NULL,
                kind TEXT NOT NULL,
                label TEXT NOT NULL,
                time_json TEXT NOT NULL,
                location TEXT
            );
            CREATE TABLE event_participant (
                event_id TEXT NOT NULL,
                entity_id TEXT NOT NULL,
                role TEXT NOT NULL
            );
            CREATE TABLE claim (
                id TEXT PRIMARY KEY,
                subject TEXT NOT NULL,
                predicate TEXT NOT NULL,
                value_json TEXT NOT NULL,
                segment TEXT NOT NULL,
                valid_from TEXT,
                valid_to TEXT,
                assertion_mode TEXT NOT NULL,
                polarity TEXT NOT NULL
            );
            CREATE TABLE claim_supersedes (
                claim_id TEXT NOT NULL,
                superseded_claim_id TEXT NOT NULL,
                PRIMARY KEY (claim_id, superseded_claim_id)
            );
            CREATE TABLE diagnostic (
                fingerprint TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                severity TEXT NOT NULL,
                message TEXT NOT NULL,
                worldline TEXT,
                waived INTEGER NOT NULL,
                claims_json TEXT NOT NULL,
                events_json TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                proof_json TEXT NOT NULL
            );
            CREATE INDEX idx_claim_subject ON claim(subject);
            CREATE INDEX idx_claim_predicate ON claim(predicate);
            CREATE INDEX idx_event_segment ON event(segment);
            CREATE INDEX idx_diagnostic_code ON diagnostic(code);
            """
        )
        # Keep the materialized build byte/schema-stable across Python/SQLite
        # distributions.  Some runtimes compile SQLite with FTS5 and others do
        # not, so a virtual-table fallback would make one build hash describe
        # two different artifacts.  v0 uses this portable table; an optional
        # local search index can be derived outside the immutable build.
        connection.execute(
            "CREATE TABLE search_text(kind TEXT NOT NULL, object_id TEXT NOT NULL, text TEXT NOT NULL)"
        )
        connection.execute("CREATE INDEX idx_search_text_object ON search_text(kind, object_id)")

        connection.executemany(
            "INSERT INTO metadata(key, value) VALUES (?, ?)",
            [
                ("build_hash", graph.build_hash),
                ("compiler_version", __version__),
                ("schema_version", graph.definition.schema_version),
                ("sqlite_schema_version", SQLITE_SCHEMA_VERSION),
            ],
        )
        for revision in sorted(graph.source_revisions.values(), key=lambda item: item.id):
            connection.execute(
                "INSERT INTO source_revision VALUES (?, ?, ?, ?, ?, ?)",
                (
                    revision.id,
                    revision.source_id,
                    revision.path,
                    revision.content_sha256,
                    revision.line_count,
                    revision.edition,
                ),
            )
        for span in sorted(graph.evidence_spans.values(), key=lambda item: item.id):
            connection.execute(
                "INSERT INTO evidence_span VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    span.id,
                    span.source_revision_id,
                    span.source_id,
                    span.line_start,
                    span.line_end,
                    span.text,
                    span.quote_sha256,
                    int(span.valid),
                    span.issue,
                ),
            )
            connection.execute(
                "INSERT INTO search_text(kind, object_id, text) VALUES (?, ?, ?)",
                ("evidence", span.id, span.text),
            )
        for entity in sorted(graph.definition.entities, key=lambda item: item.id):
            connection.execute(
                "INSERT INTO entity VALUES (?, ?, ?, ?)",
                (entity.id, entity.kind, entity.name, entity.description),
            )
            searchable = [entity.name, entity.description or ""]
            for alias in entity.aliases:
                if isinstance(alias, str):
                    alias_value, segment, valid_from, valid_to = alias, None, None, None
                else:
                    alias_value = alias.value
                    segment = alias.segment
                    valid_from = alias.valid_from
                    valid_to = alias.valid_to
                searchable.append(alias_value)
                connection.execute(
                    "INSERT INTO alias VALUES (?, ?, ?, ?, ?)",
                    (entity.id, alias_value, segment, valid_from, valid_to),
                )
            connection.execute(
                "INSERT INTO search_text(kind, object_id, text) VALUES (?, ?, ?)",
                ("entity", entity.id, "\n".join(searchable)),
            )
        for segment in sorted(graph.definition.segments, key=lambda item: item.id):
            connection.execute(
                "INSERT INTO segment VALUES (?, ?, ?, ?, ?)",
                (segment.id, segment.parent, segment.edge, segment.boundary_event, segment.label),
            )
        for worldline in sorted(graph.definition.worldlines, key=lambda item: item.id):
            connection.execute(
                "INSERT INTO worldline VALUES (?, ?)", (worldline.id, worldline.label)
            )
            for ordinal, segment_id in enumerate(worldline.route):
                connection.execute(
                    "INSERT INTO worldline_segment VALUES (?, ?, ?)",
                    (worldline.id, segment_id, ordinal),
                )
        for event in sorted(graph.definition.events, key=lambda item: item.id):
            connection.execute(
                "INSERT INTO event VALUES (?, ?, ?, ?, ?, ?)",
                (
                    event.id,
                    event.segment,
                    event.kind,
                    event.label,
                    _json(event.time.model_dump(mode="json", exclude_none=True)),
                    event.location,
                ),
            )
            connection.execute(
                "INSERT INTO search_text(kind, object_id, text) VALUES (?, ?, ?)",
                ("event", event.id, event.label),
            )
            for participant in event.participants:
                connection.execute(
                    "INSERT INTO event_participant VALUES (?, ?, ?)",
                    (event.id, participant.entity, participant.role),
                )
        for claim in sorted(graph.definition.claims, key=lambda item: item.id):
            connection.execute(
                "INSERT INTO claim VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    claim.id,
                    claim.subject,
                    claim.predicate,
                    _json(claim.value),
                    claim.segment,
                    claim.valid.from_event,
                    claim.valid.to_event,
                    claim.assertion_mode,
                    claim.polarity,
                ),
            )
            for superseded_claim_id in sorted(set(claim.supersedes)):
                connection.execute(
                    "INSERT INTO claim_supersedes VALUES (?, ?)",
                    (claim.id, superseded_claim_id),
                )
        for diagnostic in graph.diagnostics:
            connection.execute(
                "INSERT INTO diagnostic VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    diagnostic.fingerprint,
                    diagnostic.code,
                    diagnostic.severity,
                    diagnostic.message,
                    diagnostic.worldline,
                    int(diagnostic.waived),
                    _json(diagnostic.claims),
                    _json(diagnostic.events),
                    _json(diagnostic.evidence),
                    _json(diagnostic.proof),
                ),
            )
        connection.commit()
    finally:
        connection.close()
    return path


__all__ = ["write_sqlite"]
