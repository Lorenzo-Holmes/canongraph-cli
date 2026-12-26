from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from canongraph.compiler import compile_project
from canongraph.errors import ProjectLoadError


ROOT = Path(__file__).parents[1]
HARBOR = ROOT / "examples" / "harbor-9"


def test_harbor_build_is_deterministic_and_branch_scoped() -> None:
    first = compile_project(HARBOR)
    second = compile_project(HARBOR)
    assert first.build_hash == second.build_hash
    assert len(first.evidence_spans) == 23
    assert all(span.valid for span in first.evidence_spans.values())
    assert "event.prime.lin-death" in first.event_graphs["prime"]
    assert "event.prime.lin-death" not in first.event_graphs["echo"]
    assert "event.echo.lin-rescued" in first.event_graphs["echo"]


def test_source_edit_marks_evidence_stale_and_changes_hash(tmp_path: Path) -> None:
    project = tmp_path / "harbor"
    shutil.copytree(HARBOR, project)
    before = compile_project(project)
    source = project / "sources" / "01-prime.md"
    source.write_text(source.read_text(encoding="utf-8").replace("P01｜", "P01｜修订：", 1), encoding="utf-8")
    after = compile_project(project)
    assert before.build_hash != after.build_hash
    assert any(not span.valid for span in after.evidence_spans.values())


def test_duplicate_ids_are_rejected_before_compilation(tmp_path: Path) -> None:
    project = tmp_path / "duplicate"
    shutil.copytree(HARBOR, project)
    entities_path = project / "canon" / "entities.yaml"
    payload = yaml.safe_load(entities_path.read_text(encoding="utf-8"))
    payload["entities"].append(dict(payload["entities"][0]))
    entities_path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ProjectLoadError, match="Duplicate ID"):
        compile_project(project)
