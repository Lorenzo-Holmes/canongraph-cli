from __future__ import annotations

import json
import math
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError
from yaml.constructor import ConstructorError

from .errors import ProjectLoadError
from .models import ProjectDefinition


_LIST_SECTIONS = (
    "sources",
    "segments",
    "worldlines",
    "entities",
    "events",
    "predicates",
    "claims",
    "temporal_constraints",
)
_KNOWN_FIELDS = frozenset(ProjectDefinition.model_fields)


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as exc:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "found an unhashable mapping key",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


class _DuplicateJsonKey(ValueError):
    pass


class _NonJsonValue(ValueError):
    """A parsed YAML/JSON value cannot be represented by standard JSON."""


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateJsonKey(f"found duplicate key {key!r}")
        result[key] = value
    return result


def _json_path(parent: str, key: str) -> str:
    """Return an unambiguous, stable path for a string mapping key."""

    return f"{parent}[{json.dumps(key, ensure_ascii=True)}]"


def _non_finite_name(value: float) -> str:
    if math.isnan(value):
        return "NaN"
    if value > 0:
        return "Infinity"
    return "-Infinity"


def _ensure_standard_json_value(
    value: Any,
    *,
    location: str = "$",
    active_containers: set[int] | None = None,
) -> None:
    """Reject YAML-only values before they can affect the canonical build.

    ``yaml.SafeLoader`` intentionally constructs useful Python objects such as
    sets, bytes, dates, and tuples.  Those objects do not have a standard JSON
    representation and can make later normalization lossy or order-dependent.
    CanonGraph's authoring boundary is therefore the JSON data model even when
    the source syntax is YAML.
    """

    if value is None or isinstance(value, (str, bool, int)):
        return

    if isinstance(value, float):
        if not math.isfinite(value):
            raise _NonJsonValue(
                f"non-finite number at {location}: {_non_finite_name(value)}"
            )
        return

    if isinstance(value, dict):
        invalid_key_types = sorted(
            {type(key).__name__ for key in value if not isinstance(key, str)}
        )
        if invalid_key_types:
            raise _NonJsonValue(
                f"mapping key at {location} must be a string; "
                f"got {invalid_key_types[0]}"
            )

        active = active_containers if active_containers is not None else set()
        identity = id(value)
        if identity in active:
            raise _NonJsonValue(f"cyclic container reference at {location}")
        active.add(identity)
        try:
            # Sorting is deliberate: malformed mappings always report the same
            # first failing path, independent of insertion or hash order.
            for key in sorted(value):
                _ensure_standard_json_value(
                    value[key],
                    location=_json_path(location, key),
                    active_containers=active,
                )
        finally:
            active.remove(identity)
        return

    if isinstance(value, list):
        active = active_containers if active_containers is not None else set()
        identity = id(value)
        if identity in active:
            raise _NonJsonValue(f"cyclic container reference at {location}")
        active.add(identity)
        try:
            for index, item in enumerate(value):
                _ensure_standard_json_value(
                    item,
                    location=f"{location}[{index}]",
                    active_containers=active,
                )
        finally:
            active.remove(identity)
        return

    raise _NonJsonValue(
        f"value at {location} has unsupported type {type(value).__name__}"
    )


def discover_definition_files(root: Path) -> list[Path]:
    """Return Canon authoring files in a platform-independent stable order."""

    canon_dir = root / "canon"
    if not canon_dir.is_dir():
        raise ProjectLoadError(f"Canon directory does not exist: {canon_dir}")
    paths = [
        path
        for path in canon_dir.rglob("*")
        if path.is_file() and path.suffix.lower() in {".yaml", ".yml", ".json"}
    ]
    paths.sort(key=lambda path: path.relative_to(canon_dir).as_posix())
    if not paths:
        raise ProjectLoadError(f"No YAML or JSON definitions found in {canon_dir}")
    return paths


def load_definition_file(path: Path) -> dict[str, Any]:
    """Load one YAML/JSON mapping while rejecting duplicate mapping keys."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ProjectLoadError(f"Could not read {path}: {exc}") from exc

    try:
        if path.suffix.lower() == ".json":
            value = json.loads(text, object_pairs_hook=_unique_json_object)
        else:
            value = yaml.load(text, Loader=_UniqueKeyLoader)
    except (json.JSONDecodeError, yaml.YAMLError, _DuplicateJsonKey) as exc:
        raise ProjectLoadError(f"Could not parse {path}: {exc}") from exc

    if value is None:
        return {}
    try:
        _ensure_standard_json_value(value)
    except _NonJsonValue as exc:
        raise ProjectLoadError(f"Invalid value in {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ProjectLoadError(f"Top-level value in {path} must be a mapping")
    return value


def load_project_definition(root: Path) -> ProjectDefinition:
    """Load and merge all ``canon/**/*.yaml|yml|json`` authoring files.

    List sections are appended in stable file order. IDs must be unique within
    their section. ``project`` mappings are deep-merged only when duplicate
    leaves agree, which prevents a file-order-dependent result.
    """

    root = Path(root).expanduser().resolve()
    pending_review = root / ".canongraph" / "review-transaction.json"
    if pending_review.exists():
        raise ProjectLoadError(
            "An unfinished proposal review transaction must be recovered with "
            f"'canon review --project {root}' before compiling"
        )
    merged: dict[str, Any] = {section: [] for section in _LIST_SECTIONS}
    id_origins: dict[str, dict[str, Path]] = {section: {} for section in _LIST_SECTIONS}
    schema_origin: Path | None = None
    project_origins: dict[tuple[str, ...], Path] = {}

    for path in discover_definition_files(root):
        payload = load_definition_file(path)
        unknown = sorted(set(payload) - _KNOWN_FIELDS)
        if unknown:
            raise ProjectLoadError(
                f"Unknown top-level field {unknown[0]!r} in {path.relative_to(root)}"
            )

        if "schema_version" in payload:
            incoming = payload["schema_version"]
            if "schema_version" in merged and merged["schema_version"] != incoming:
                assert schema_origin is not None
                raise ProjectLoadError(
                    "Conflicting schema_version values in "
                    f"{schema_origin.relative_to(root)} and {path.relative_to(root)}"
                )
            merged["schema_version"] = incoming
            schema_origin = schema_origin or path

        if "project" in payload:
            project_value = payload["project"]
            if not isinstance(project_value, Mapping):
                raise ProjectLoadError(
                    f"Field 'project' in {path.relative_to(root)} must be a mapping"
                )
            target = merged.setdefault("project", {})
            assert isinstance(target, dict)
            _merge_project_mapping(
                target,
                project_value,
                source=path,
                root=root,
                origins=project_origins,
            )

        for section in _LIST_SECTIONS:
            if section not in payload:
                continue
            values = payload[section]
            if not isinstance(values, list):
                raise ProjectLoadError(
                    f"Field {section!r} in {path.relative_to(root)} must be a list"
                )
            for value in values:
                if isinstance(value, Mapping) and isinstance(value.get("id"), str):
                    identifier = value["id"]
                    previous = id_origins[section].get(identifier)
                    if previous is not None:
                        raise ProjectLoadError(
                            f"Duplicate ID {identifier!r} in section {section!r}: "
                            f"{previous.relative_to(root)} and {path.relative_to(root)}"
                        )
                    id_origins[section][identifier] = path
                merged[section].append(value)

    try:
        return ProjectDefinition.model_validate(merged)
    except ValidationError as exc:
        raise ProjectLoadError(f"Invalid Canon definition: {exc}") from exc


def load_project(root: Path) -> ProjectDefinition:
    """Short public alias for :func:`load_project_definition`."""

    return load_project_definition(root)


def _merge_project_mapping(
    target: dict[str, Any],
    incoming: Mapping[str, Any],
    *,
    source: Path,
    root: Path,
    origins: dict[tuple[str, ...], Path],
    prefix: tuple[str, ...] = (),
) -> None:
    for key in sorted(incoming):
        key_path = (*prefix, str(key))
        value = incoming[key]
        if key not in target:
            target[key] = value
            origins[key_path] = source
            continue
        current = target[key]
        if isinstance(current, dict) and isinstance(value, Mapping):
            _merge_project_mapping(
                current,
                value,
                source=source,
                root=root,
                origins=origins,
                prefix=key_path,
            )
            continue
        if current != value:
            previous = origins.get(key_path, source)
            dotted = ".".join(key_path)
            raise ProjectLoadError(
                f"Conflicting project field {dotted!r} in "
                f"{previous.relative_to(root)} and {source.relative_to(root)}"
            )


__all__ = [
    "discover_definition_files",
    "load_definition_file",
    "load_project",
    "load_project_definition",
]
