from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .models import CompiledGraph
from .errors import CompilationError
from .waivers import load_waivers
from .version import __version__


BUILD_FORMAT_VERSION = "canongraph/build-v2"
RULES_VERSION = "canongraph/core-rules-v2"
BUILD_ARTIFACTS = (
    "graph.json",
    "diagnostics.json",
    "provenance.json",
    "results.sarif",
    "report.html",
    "canon.sqlite",
)


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate manifest field {key!r}")
        result[key] = value
    return result


def _reject_non_finite_json(value: str) -> Any:
    raise ValueError(f"non-finite manifest number {value}")


def finalize_build_hash(graph: CompiledGraph) -> str:
    waiver_path = graph.root / "waivers.yaml"
    waivers = load_waivers(waiver_path)
    payload = {
        "build_format_version": BUILD_FORMAT_VERSION,
        "compiler_version": __version__,
        "rules_version": RULES_VERSION,
        "ir": graph.normalized,
        "waivers": waivers,
    }
    graph.build_hash = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return graph.build_hash


def write_build(graph: CompiledGraph) -> Path:
    from .report import render_html
    from .sarif import to_sarif
    from .storage import write_sqlite

    target = graph.root / "build" / graph.build_hash
    target.mkdir(parents=True, exist_ok=True)

    if _committed_build_is_valid(target, graph):
        _write_latest(graph.root / "build", graph.build_hash)
        return target

    _write_json(target / "graph.json", graph.normalized)
    _write_json(
        target / "diagnostics.json",
        [item.model_dump(mode="json", exclude_none=True) for item in graph.diagnostics],
    )
    _write_json(
        target / "provenance.json",
        {
            "source_revisions": {
                key: value.model_dump(mode="json", exclude_none=True)
                for key, value in sorted(graph.source_revisions.items())
            },
            "evidence_spans": {
                key: value.model_dump(mode="json", exclude_none=True)
                for key, value in sorted(graph.evidence_spans.items())
            },
        },
    )
    _write_json(target / "results.sarif", to_sarif(graph))
    _atomic_write_text(target / "report.html", render_html(graph))
    _atomic_write_sqlite(graph, target / "canon.sqlite", write_sqlite)

    artifacts = list(BUILD_ARTIFACTS)

    manifest = {
        "schema_version": graph.definition.schema_version,
        "build_format_version": BUILD_FORMAT_VERSION,
        "rules_version": RULES_VERSION,
        "compiler_version": __version__,
        "build_hash": graph.build_hash,
        "errors": graph.error_count,
        "warnings": graph.warning_count,
        "waiver_as_of": graph.normalized.get("_build", {}).get("waiver_as_of"),
        "waived": sum(item.waived for item in graph.diagnostics),
        "artifacts": artifacts,
        "artifact_sha256": {
            name: _sha256_file(target / name)
            for name in artifacts
        },
    }
    _write_json(target / "manifest.json", manifest)
    _write_latest(graph.root / "build", graph.build_hash)
    return target


def _write_json(path: Path, value: Any) -> None:
    _atomic_write_text(
        path,
        json.dumps(
            value,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n",
    )


def _atomic_write_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise


def _atomic_write_sqlite(graph: CompiledGraph, path: Path, writer: Any) -> None:
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        writer(graph, temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _committed_build_is_valid(target: Path, graph: CompiledGraph) -> bool:
    manifest_path = target / "manifest.json"
    if not manifest_path.exists() and not manifest_path.is_symlink():
        return False
    try:
        manifest = json.loads(
            manifest_path.read_text(encoding="utf-8"),
            object_pairs_hook=_unique_json_object,
            parse_constant=_reject_non_finite_json,
        )
    except (OSError, UnicodeError, ValueError) as exc:
        raise CompilationError(
            f"Existing build {graph.build_hash} has an unreadable manifest"
        ) from exc
    if not isinstance(manifest, dict):
        raise CompilationError(
            f"Existing build {graph.build_hash} manifest must be a JSON object"
        )

    expected_metadata = {
        "schema_version": graph.definition.schema_version,
        "build_format_version": BUILD_FORMAT_VERSION,
        "rules_version": RULES_VERSION,
        "compiler_version": __version__,
        "build_hash": graph.build_hash,
        "errors": graph.error_count,
        "warnings": graph.warning_count,
        "waiver_as_of": graph.normalized.get("_build", {}).get("waiver_as_of"),
        "waived": sum(item.waived for item in graph.diagnostics),
        "artifacts": list(BUILD_ARTIFACTS),
    }
    expected_fields = {*expected_metadata, "artifact_sha256"}
    actual_fields = set(manifest)
    if actual_fields != expected_fields:
        missing = sorted(expected_fields - actual_fields)
        extra = sorted(actual_fields - expected_fields)
        details = []
        if missing:
            details.append(f"missing fields: {', '.join(missing)}")
        if extra:
            details.append(f"unexpected fields: {', '.join(extra)}")
        raise CompilationError(
            f"Existing build {graph.build_hash} has an invalid manifest ({'; '.join(details)})"
        )

    for field, expected in expected_metadata.items():
        if type(manifest[field]) is not type(expected) or manifest[field] != expected:
            raise CompilationError(
                f"Existing build {graph.build_hash} manifest field {field!r} does not match"
            )

    checksums = manifest["artifact_sha256"]
    required = set(BUILD_ARTIFACTS)
    if not isinstance(checksums, dict) or set(checksums) != required:
        raise CompilationError(
            f"Existing build {graph.build_hash} has an incomplete artifact manifest"
        )
    for name, expected in sorted(checksums.items()):
        path = target / name
        if not path.is_file() or _sha256_file(path) != expected:
            raise CompilationError(
                f"Existing build {graph.build_hash} failed integrity verification at {name}"
            )
    return True


def _write_latest(build_root: Path, build_hash: str) -> None:
    _atomic_write_text(build_root / "LATEST", build_hash + "\n")


def diff_builds(left: Path, right: Path) -> dict[str, Any]:
    left_graph = _load_graph_path(left)
    right_graph = _load_graph_path(right)
    result: dict[str, Any] = {"sections": {}}
    for section in ("entities", "events", "claims", "worldlines", "segments"):
        before = {item["id"]: item for item in left_graph.get(section, [])}
        after = {item["id"]: item for item in right_graph.get(section, [])}
        result["sections"][section] = {
            "added": sorted(after.keys() - before.keys()),
            "removed": sorted(before.keys() - after.keys()),
            "changed": sorted(key for key in before.keys() & after.keys() if before[key] != after[key]),
        }
    return result


def _load_graph_path(path: Path) -> dict[str, Any]:
    if path.is_dir():
        path = path / "graph.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise CompilationError(f"Build graph must be a JSON object: {path}")
    for section in ("entities", "events", "claims", "worldlines", "segments"):
        items = value.get(section, [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) or not isinstance(item.get("id"), str)
            for item in items
        ):
            raise CompilationError(
                f"Build graph section {section!r} must be a list of ID objects: {path}"
            )
    return value
