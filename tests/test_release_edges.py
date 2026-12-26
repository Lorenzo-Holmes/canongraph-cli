from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

import canongraph.proposals as proposals
from canongraph.project import init_project
from canongraph.proposals import decide_candidate, run_mock_extraction
from canongraph.schemas import SCHEMA_NAMES, load_schema, schema_resource


def _stage_candidate(root: Path, candidate: dict[str, object]) -> None:
    fixture = root / "fixture.json"
    fixture.write_text(json.dumps({"candidates": [candidate]}), encoding="utf-8")
    run_mock_extraction(root, fixture)


def _valid_candidate() -> dict[str, object]:
    return {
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


def test_invalid_accept_does_not_record_a_decision(tmp_path: Path) -> None:
    init_project(tmp_path, "Invalid review")
    candidate = _valid_candidate()
    candidate["payload"] = {"id": "claim.invalid"}
    _stage_candidate(tmp_path, candidate)

    with pytest.raises(ValidationError):
        decide_candidate(tmp_path, "candidate-1", "accepted", reviewer="tester")

    assert not (tmp_path / "proposals" / "decisions.jsonl").exists()
    assert not (tmp_path / "canon" / "accepted-proposals.yaml").exists()


def test_failed_transaction_intent_write_does_not_change_review_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_project(tmp_path, "Failed review")
    _stage_candidate(tmp_path, _valid_candidate())
    original = proposals._atomic_write_text

    def fail_intent(path: Path, content: str) -> None:
        if path.name == "review-transaction.json":
            raise OSError("simulated transaction intent failure")
        original(path, content)

    monkeypatch.setattr(proposals, "_atomic_write_text", fail_intent)
    with pytest.raises(OSError, match="simulated transaction intent failure"):
        decide_candidate(tmp_path, "candidate-1", "accepted", reviewer="tester")

    assert not (tmp_path / "proposals" / "decisions.jsonl").exists()
    assert not (tmp_path / "canon" / "accepted-proposals.yaml").exists()


def test_bundled_schemas_match_public_source_files() -> None:
    public_schema_dir = Path(__file__).parents[1] / "schemas"
    assert tuple(sorted(path.name for path in public_schema_dir.glob("*.json"))) == tuple(sorted(SCHEMA_NAMES))

    for name in SCHEMA_NAMES:
        resource = schema_resource(name)
        assert resource.is_file()
        assert resource.read_bytes() == (public_schema_dir / name).read_bytes()
        assert load_schema(name)["$schema"].startswith("https://json-schema.org/")


def test_unknown_schema_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown CanonGraph schema"):
        schema_resource("../private.json")
