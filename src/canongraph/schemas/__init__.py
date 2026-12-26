"""Bundled public JSON Schema resources."""

from __future__ import annotations

import json
from importlib.resources import files
from importlib.resources.abc import Traversable
from typing import Any

SCHEMA_NAMES = (
    "canongraph-v0.schema.json",
    "claims.schema.json",
    "entities.schema.json",
    "events.schema.json",
    "predicates.schema.json",
    "project.schema.json",
    "segments.schema.json",
    "sources.schema.json",
    "worldlines.schema.json",
)


def schema_resource(name: str = "canongraph-v0.schema.json") -> Traversable:
    """Return an importlib resource for a bundled public schema."""

    if name not in SCHEMA_NAMES:
        raise ValueError(f"Unknown CanonGraph schema: {name}")
    return files(__package__).joinpath(name)


def load_schema(name: str = "canongraph-v0.schema.json") -> dict[str, Any]:
    """Load a bundled public schema as a JSON object."""

    return json.loads(schema_resource(name).read_text(encoding="utf-8"))


__all__ = ["SCHEMA_NAMES", "load_schema", "schema_resource"]
