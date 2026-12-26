from __future__ import annotations

from pathlib import Path

import networkx as nx
import pytest
import yaml

from canongraph.compiler import compile_project
from canongraph.errors import CompilationError, ProjectLoadError


def _write(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(value, allow_unicode=True, sort_keys=False), encoding="utf-8")


def _project(tmp_path: Path) -> Path:
    _write(
        tmp_path / "canon" / "structure.yaml",
        {
            "segments": [
                {"id": "seg.common"},
                {"id": "seg.prime", "parent": "seg.common", "edge": "forks"},
            ],
            "worldlines": [{"id": "prime", "route": ["seg.common", "seg.prime"]}],
            "sources": [{"id": "src.scene", "path": "scene.md"}],
        },
    )
    _write(
        tmp_path / "canon" / "events.yaml",
        {
            "events": [
                {
                    "id": "event.one",
                    "segment": "seg.common",
                    "label": "One",
                    "time": {"kind": "ordinal", "at": 1},
                    "evidence": [
                        {
                            "source": "src.scene",
                            "line_start": 1,
                            "quote": "First line",
                        }
                    ],
                },
                {
                    "id": "event.two",
                    "segment": "seg.prime",
                    "label": "Two",
                    "time": {"kind": "ordinal", "at": 2},
                },
            ]
        },
    )
    source = tmp_path / "sources" / "scene.md"
    source.parent.mkdir(parents=True)
    source.write_text("First line\nSecond line\n", encoding="utf-8")
    return tmp_path


def test_compile_is_stable_and_builds_worldline_order(tmp_path: Path) -> None:
    root = _project(tmp_path)
    first = compile_project(root)
    second = compile_project(root)
    assert first.build_hash == second.build_hash
    assert len(first.build_hash) == 64
    assert first.event_times == {"event.one": 1.0, "event.two": 2.0}
    assert nx.has_path(first.event_graphs["prime"], "event.one", "event.two")
    assert all(span.valid for span in first.evidence_spans.values())


def test_duplicate_ids_fail_deterministically(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(root / "canon" / "duplicate.yaml", {"events": [{"id": "event.one"}]})
    with pytest.raises(ProjectLoadError, match="Duplicate ID 'event.one'"):
        compile_project(root)


def test_stale_quote_is_retained_as_invalid_evidence(tmp_path: Path) -> None:
    root = _project(tmp_path)
    (root / "sources" / "scene.md").write_text("Changed\n", encoding="utf-8")
    graph = compile_project(root)
    span = next(iter(graph.evidence_spans.values()))
    assert span.valid is False
    assert span.issue == "quote does not match selected source lines"


def test_worldline_must_follow_segment_parent_chain(tmp_path: Path) -> None:
    root = _project(tmp_path)
    _write(
        root / "canon" / "structure.yaml",
        {
            "segments": [
                {"id": "seg.common"},
                {"id": "seg.prime", "parent": "seg.common", "edge": "forks"},
            ],
            "worldlines": [{"id": "prime", "route": ["seg.prime"]}],
            "sources": [{"id": "src.scene", "path": "scene.md"}],
        },
    )
    with pytest.raises(CompilationError, match="must start at a root segment"):
        compile_project(root)
