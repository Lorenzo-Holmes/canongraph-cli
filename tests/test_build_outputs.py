from __future__ import annotations

import json
import hashlib
import shutil
import sqlite3
from pathlib import Path

import pytest

from canongraph.build import diff_builds, finalize_build_hash, write_build
from canongraph.compiler import compile_project
from canongraph.errors import CompilationError
from canongraph.rules import run_rules


ROOT = Path(__file__).parents[1]
HARBOR = ROOT / "examples" / "harbor-9"


def test_end_to_end_build_writes_queryable_evidence_linked_artifacts(tmp_path: Path) -> None:
    project = tmp_path / "harbor"
    shutil.copytree(HARBOR, project, ignore=shutil.ignore_patterns("build", ".canongraph"))
    graph = compile_project(project)
    graph.diagnostics = run_rules(graph)
    finalize_build_hash(graph)
    target = write_build(graph)

    expected = {
        "manifest.json",
        "graph.json",
        "diagnostics.json",
        "provenance.json",
        "results.sarif",
        "report.html",
        "canon.sqlite",
    }
    assert expected <= {path.name for path in target.iterdir()}
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["build_hash"] == graph.build_hash
    assert manifest["errors"] == 5
    assert manifest["warnings"] == 1
    assert set(manifest["artifact_sha256"]) == expected - {"manifest.json"}
    for name, expected_hash in manifest["artifact_sha256"].items():
        assert hashlib.sha256((target / name).read_bytes()).hexdigest() == expected_hash

    sarif = json.loads((target / "results.sarif").read_text(encoding="utf-8"))
    assert len(sarif["runs"][0]["results"]) == 6
    assert all(result.get("partialFingerprints") for result in sarif["runs"][0]["results"])

    report = (target / "report.html").read_text(encoding="utf-8")
    assert "Harbor-9" in report
    assert "CG005_ACTION_AFTER_DEATH" in report
    assert graph.build_hash in report

    connection = sqlite3.connect(target / "canon.sqlite")
    try:
        assert connection.execute("SELECT COUNT(*) FROM entity").fetchone()[0] == 13
        assert connection.execute("SELECT COUNT(*) FROM event").fetchone()[0] == 17
        assert connection.execute("SELECT COUNT(*) FROM claim").fetchone()[0] == 33
        assert connection.execute("SELECT COUNT(*) FROM diagnostic").fetchone()[0] == 6
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='search_text'"
        ).fetchone()[0] == 1
        assert connection.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='search_fts'"
        ).fetchone()[0] == 0
    finally:
        connection.close()

    assert all(not values for section in diff_builds(target, target)["sections"].values() for values in section.values())


def test_committed_build_is_reused_and_corruption_is_not_overwritten(tmp_path: Path) -> None:
    project = tmp_path / "harbor"
    shutil.copytree(HARBOR, project, ignore=shutil.ignore_patterns("build", ".canongraph"))
    graph = compile_project(project)
    graph.diagnostics = run_rules(graph)
    finalize_build_hash(graph)
    target = write_build(graph)
    before = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in target.iterdir()
        if path.is_file()
    }

    assert write_build(graph) == target
    after = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in target.iterdir()
        if path.is_file()
    }
    assert before == after

    (target / "graph.json").write_text("corrupted\n", encoding="utf-8")
    with pytest.raises(CompilationError, match="failed integrity verification at graph.json"):
        write_build(graph)
