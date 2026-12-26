from __future__ import annotations

from pathlib import Path

import yaml

from canongraph.compiler import compile_project
from canongraph.project import init_project
from canongraph.rules import run_rules


def test_timeless_dead_state_applies_to_later_action_and_missing_evidence_is_reported(
    tmp_path: Path,
) -> None:
    paths = init_project(tmp_path, "Edge cases")
    (paths.canon / "entities.yaml").write_text(
        yaml.safe_dump(
            {"entities": [{"id": "character.a", "kind": "character", "name": "A"}]},
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (paths.canon / "predicates.yaml").write_text(
        yaml.safe_dump(
            {
                "predicates": [
                    {
                        "id": "life_status",
                        "subject_kinds": ["character"],
                        "value_type": "enum",
                        "enum": ["alive", "dead"],
                        "cardinality": "one",
                        "temporal": "state",
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (paths.canon / "events.yaml").write_text(
        yaml.safe_dump(
            {
                "events": [
                    {
                        "id": "event.action",
                        "segment": "seg.main",
                        "label": "A acts",
                        "time": {"kind": "exact", "at": 10},
                        "participants": [{"entity": "character.a", "role": "actor"}],
                    }
                ],
                "temporal_constraints": [],
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    (paths.canon / "claims.yaml").write_text(
        yaml.safe_dump(
            {
                "claims": [
                    {
                        "id": "claim.a-dead",
                        "subject": "character.a",
                        "predicate": "life_status",
                        "value": "dead",
                        "segment": "seg.main",
                    }
                ]
            },
            sort_keys=False,
        ),
        encoding="utf-8",
    )
    diagnostics = run_rules(compile_project(tmp_path))
    codes = [item.code for item in diagnostics]
    assert "CG005_ACTION_AFTER_DEATH" in codes
    assert codes.count("CG009_INVALID_EVIDENCE") == 2
