from __future__ import annotations

from datetime import date
from pathlib import Path

from .build import finalize_build_hash, write_build
from .compiler import compile_project
from .models import CompiledGraph
from .rules import run_rules
from .waivers import apply_waivers, load_waivers


def audit_project(
    root: str | Path,
    *,
    as_of: str | date | None = None,
) -> CompiledGraph:
    """Run the complete deterministic audit pipeline for one project.

    This is the recommended Python entry point.  It compiles accepted Canon,
    runs the core rules, applies fingerprint-specific waivers, and finalizes
    the content-addressed build hash in the same order as the CLI.
    """

    project_root = Path(root).expanduser().resolve()
    evaluation_date = _evaluation_date(as_of)
    graph = compile_project(project_root)
    graph.diagnostics = run_rules(graph)
    apply_waivers(
        graph.diagnostics,
        load_waivers(project_root / "waivers.yaml"),
        as_of=evaluation_date,
    )
    if evaluation_date is not None:
        graph.normalized["_build"] = {"waiver_as_of": evaluation_date.isoformat()}
    finalize_build_hash(graph)
    return graph


def build_project(
    root: str | Path,
    *,
    as_of: str | date | None = None,
) -> Path:
    """Audit a project and atomically materialize its immutable build."""

    return write_build(audit_project(root, as_of=as_of))


def _evaluation_date(value: str | date | None) -> date | None:
    if value is None or isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("as_of must use YYYY-MM-DD") from exc


__all__ = ["audit_project", "build_project"]
