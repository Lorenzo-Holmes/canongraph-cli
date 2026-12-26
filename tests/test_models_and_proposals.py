from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import yaml
import pytest

from canongraph.models import ClaimDefinition, TimeExpression
from canongraph.project import init_project
from canongraph.proposals import decide_candidate, list_candidates, run_mock_extraction
from canongraph.waivers import append_waiver, apply_waivers, load_waivers
from canongraph.models import Diagnostic


def test_time_expression_requires_value() -> None:
    try:
        TimeExpression(kind="exact")
    except ValueError as exc:
        assert "requires 'at'" in str(exc)
    else:
        raise AssertionError("exact time without at should fail")


def test_init_project_creates_human_readable_canon(tmp_path: Path) -> None:
    paths = init_project(tmp_path, "Example")
    assert paths.config.exists()
    assert (paths.canon / "segments.yaml").exists()
    assert yaml.safe_load((paths.canon / "worldlines.yaml").read_text(encoding="utf-8"))["worldlines"][0]["id"] == "main"


def test_mock_proposal_requires_review_before_becoming_claim(tmp_path: Path) -> None:
    init_project(tmp_path, "Review")
    candidate = {
        "candidate_id": "candidate-1",
        "kind": "claim",
        "payload": {
            "id": "claim.test",
            "subject": "character.test",
            "predicate": "located_at",
            "value": "location.test",
            "segment": "seg.main",
            "valid": {},
            "evidence": [],
        },
    }
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps({"candidates": [candidate]}), encoding="utf-8")

    run_mock_extraction(tmp_path, fixture)
    assert list_candidates(tmp_path)[0]["decision"] == "pending"
    assert not (tmp_path / "canon" / "accepted-proposals.yaml").exists()

    decide_candidate(tmp_path, "candidate-1", "accepted", reviewer="tester")
    payload = yaml.safe_load((tmp_path / "canon" / "accepted-proposals.yaml").read_text(encoding="utf-8"))
    accepted = ClaimDefinition.model_validate(payload["claims"][0])
    assert accepted.id == "claim.test"
    assert list_candidates(tmp_path)[0]["decision"] == "accepted"


def test_waiver_requires_exact_fingerprint(tmp_path: Path) -> None:
    path = tmp_path / "waivers.yaml"
    append_waiver(path, "fingerprint-1", "Intentional mystery", "author", "2099-01-01")
    diagnostics = [
        Diagnostic(
            code="CG_TEST",
            severity="error",
            message="Example",
            fingerprint="fingerprint-1",
        ),
        Diagnostic(
            code="CG_TEST",
            severity="error",
            message="Different proof",
            fingerprint="fingerprint-2",
        ),
    ]
    apply_waivers(diagnostics, load_waivers(path))
    assert diagnostics[0].waived is True
    assert diagnostics[1].waived is False

    diagnostics[0].waived = False
    apply_waivers(diagnostics, load_waivers(path), as_of=date(2100, 1, 1))
    assert diagnostics[0].waived is False


def test_waiver_reason_and_owner_must_not_be_blank(tmp_path: Path) -> None:
    path = tmp_path / "waivers.yaml"
    with pytest.raises(ValueError, match="reason must not be empty"):
        append_waiver(path, "fingerprint", "   ", "owner")
    with pytest.raises(ValueError, match="owner must not be empty"):
        append_waiver(path, "fingerprint", "reason", "   ")
    assert not path.exists()


def test_waiver_loader_normalizes_dates_order_and_rejects_yaml_only_values(
    tmp_path: Path,
) -> None:
    path = tmp_path / "waivers.yaml"
    path.write_text(
        "waivers:\n"
        "  - fingerprint: z-last\n"
        "    reason: Later\n"
        "    owner: team\n"
        "    expires: 2099-01-01\n"
        "  - fingerprint: a-first\n"
        "    reason: Earlier\n"
        "    owner: team\n",
        encoding="utf-8",
    )
    loaded = load_waivers(path)
    assert [item["fingerprint"] for item in loaded] == ["a-first", "z-last"]
    assert loaded[1]["expires"] == "2099-01-01"

    path.write_text(
        "waivers:\n"
        "  - fingerprint: bad\n"
        "    reason: !!set {alpha: null, beta: null}\n"
        "    owner: team\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="reason.*non-empty string"):
        load_waivers(path)
