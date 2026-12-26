from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from canongraph import audit_project, build_project


ROOT = Path(__file__).parents[1]
HARBOR = ROOT / "examples" / "harbor-9"


def _copy_harbor(tmp_path: Path) -> Path:
    target = tmp_path / "harbor"
    shutil.copytree(
        HARBOR,
        target,
        ignore=shutil.ignore_patterns("build", ".canongraph"),
    )
    return target


def test_public_audit_matches_the_complete_cli_pipeline(tmp_path: Path) -> None:
    project = _copy_harbor(tmp_path)

    graph = audit_project(project, as_of="2026-08-20")

    assert graph.error_count == 5
    assert graph.warning_count == 1
    assert graph.normalized["_build"] == {"waiver_as_of": "2026-08-20"}
    assert len(graph.build_hash) == 64


def test_public_build_materializes_the_final_hash(tmp_path: Path) -> None:
    project = _copy_harbor(tmp_path)

    target = build_project(project, as_of="2026-08-20")

    assert target.name == (project / "build" / "LATEST").read_text(encoding="utf-8").strip()
    assert (target / "manifest.json").is_file()


def test_public_audit_rejects_implicit_or_malformed_dates(tmp_path: Path) -> None:
    project = _copy_harbor(tmp_path)

    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        audit_project(project, as_of="20-08-2026")
