from __future__ import annotations

from collections import Counter
from pathlib import Path

from canongraph.compiler import compile_project
from canongraph.rules import run_rules


ROOT = Path(__file__).parents[1]
HARBOR = ROOT / "examples" / "harbor-9"


def test_harbor_rules_emit_six_stable_evidence_linked_diagnostics() -> None:
    graph = compile_project(HARBOR)
    first = run_rules(graph)
    second = run_rules(graph)

    assert Counter(item.code for item in first) == {
        "CG004_SINGLE_VALUE_OVERLAP": 1,
        "CG005_ACTION_AFTER_DEATH": 1,
        "CG006_USE_AFTER_DESTRUCTION": 1,
        "CG007_BRANCH_LEAK": 2,
        "CG008_ALIAS_AMBIGUITY": 1,
    }
    assert len(first) == 6
    assert [item.fingerprint for item in first] == [item.fingerprint for item in second]
    assert len({item.fingerprint for item in first}) == len(first)
    assert all(len(item.fingerprint) == 64 for item in first)

    evidence_linked = [item for item in first if item.code != "CG008_ALIAS_AMBIGUITY"]
    assert all(item.evidence for item in evidence_linked)
    assert all(span_id in graph.evidence_spans for item in evidence_linked for span_id in item.evidence)
