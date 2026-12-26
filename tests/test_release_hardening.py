from __future__ import annotations

import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import yaml
from typer.testing import CliRunner

import canongraph.cli as cli_module
import canongraph.proposals as proposals
from canongraph.build import finalize_build_hash, write_build
from canongraph.cli import app
from canongraph.compiler import compile_project
from canongraph.errors import CompilationError, ProjectLoadError
from canongraph.models import ClaimDefinition
from canongraph.project import init_project
from canongraph.proposals import decide_candidate, list_candidates, run_mock_extraction
from canongraph.rules import run_rules


runner = CliRunner()


def _compiled_project(root: Path):
    init_project(root, "Release hardening")
    graph = compile_project(root)
    graph.diagnostics = run_rules(graph)
    finalize_build_hash(graph)
    return graph


def _candidate(candidate_id: str = "candidate-1", claim_id: str = "claim.test") -> dict[str, Any]:
    return {
        "candidate_id": candidate_id,
        "kind": "claim",
        "payload": {
            "id": claim_id,
            "subject": "character.test",
            "predicate": "located_at",
            "value": "location.test",
            "segment": "seg.main",
            "valid": {},
            "evidence": [],
        },
    }


def _stage(root: Path, candidate: dict[str, Any], fixture_name: str = "fixture.json") -> Path:
    fixture = root / fixture_name
    fixture.write_text(json.dumps({"candidates": [candidate]}), encoding="utf-8")
    return run_mock_extraction(root, fixture)


@pytest.mark.parametrize(
    "mutation",
    ["missing", "extra", "version", "hash", "metadata", "wrong-type"],
)
def test_committed_manifest_rejects_any_metadata_change(tmp_path: Path, mutation: str) -> None:
    graph = _compiled_project(tmp_path)
    target = write_build(graph)
    manifest_path = target / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if mutation == "missing":
        manifest.pop("compiler_version")
    elif mutation == "extra":
        manifest["unexpected"] = True
    elif mutation == "version":
        manifest["rules_version"] = "tampered"
    elif mutation == "hash":
        manifest["build_hash"] = "0" * 64
    elif mutation == "metadata":
        manifest["errors"] += 1
    else:
        manifest["errors"] = False

    tampered = json.dumps(manifest, ensure_ascii=False, sort_keys=True) + "\n"
    manifest_path.write_text(tampered, encoding="utf-8")
    with pytest.raises(CompilationError, match="manifest"):
        write_build(graph)
    assert manifest_path.read_text(encoding="utf-8") == tampered


def test_unreadable_committed_manifest_is_not_rebuilt_in_place(tmp_path: Path) -> None:
    graph = _compiled_project(tmp_path)
    target = write_build(graph)
    manifest_path = target / "manifest.json"
    manifest_path.write_text("{not-json\n", encoding="utf-8")

    with pytest.raises(CompilationError, match="unreadable manifest"):
        write_build(graph)
    assert manifest_path.read_text(encoding="utf-8") == "{not-json\n"


def test_missing_manifest_recovers_an_interrupted_build(tmp_path: Path) -> None:
    graph = _compiled_project(tmp_path)
    target = tmp_path / "build" / graph.build_hash
    target.mkdir(parents=True)
    (target / "graph.json").write_text("partial\n", encoding="utf-8")

    assert write_build(graph) == target
    assert (target / "manifest.json").is_file()
    assert json.loads((target / "graph.json").read_text(encoding="utf-8")) == graph.normalized


def test_proposal_run_uses_atomic_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    init_project(tmp_path, "Atomic proposal")
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps({"candidates": [_candidate()]}), encoding="utf-8")
    writes: list[Path] = []
    original = proposals._atomic_write_text

    def capture(path: Path, content: str) -> None:
        writes.append(path)
        original(path, content)

    monkeypatch.setattr(proposals, "_atomic_write_text", capture)
    target = run_mock_extraction(tmp_path, fixture)
    assert writes == [target]
    assert json.loads(target.read_text(encoding="utf-8"))["candidates"][0]["candidate_id"] == "candidate-1"


def test_duplicate_candidate_ids_are_rejected_across_runs(tmp_path: Path) -> None:
    init_project(tmp_path, "Duplicate proposals")
    for name, claim_id in (("run-a.json", "claim.a"), ("run-b.json", "claim.b")):
        payload = {"candidates": [_candidate("duplicate", claim_id)]}
        (tmp_path / "proposals" / name).write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate candidate_id 'duplicate'"):
        list_candidates(tmp_path)


@pytest.mark.parametrize("candidate_id", ["", "   ", "candidate id", "../candidate", None, 7])
def test_empty_or_invalid_explicit_candidate_id_is_rejected(
    tmp_path: Path,
    candidate_id: object,
) -> None:
    init_project(tmp_path, "Invalid proposal")
    candidate = _candidate()
    candidate["candidate_id"] = candidate_id
    (tmp_path / "proposals" / "run-invalid.json").write_text(
        json.dumps({"candidates": [candidate]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="Empty or invalid candidate_id"):
        list_candidates(tmp_path)


def test_review_requires_reviewer_and_candidate_can_only_be_decided_once(tmp_path: Path) -> None:
    init_project(tmp_path, "Review state")
    _stage(tmp_path, _candidate())

    with pytest.raises(ValueError, match="Reviewer must not be empty"):
        decide_candidate(tmp_path, "candidate-1", "accepted", reviewer="   ")
    assert not (tmp_path / "proposals" / "decisions.jsonl").exists()

    record = decide_candidate(tmp_path, "candidate-1", "accepted", reviewer="  tester  ")
    assert record["reviewer"] == "tester"
    with pytest.raises(ValueError, match="already accepted"):
        decide_candidate(tmp_path, "candidate-1", "rejected", reviewer="tester")


def test_two_candidates_cannot_accept_the_same_claim_id(tmp_path: Path) -> None:
    init_project(tmp_path, "Duplicate claim review")
    payload = {
        "candidates": [
            _candidate("candidate-a", "claim.same"),
            _candidate("candidate-b", "claim.same"),
        ]
    }
    fixture = tmp_path / "fixture.json"
    fixture.write_text(json.dumps(payload), encoding="utf-8")
    run_mock_extraction(tmp_path, fixture)

    decide_candidate(tmp_path, "candidate-a", "accepted", reviewer="tester")
    with pytest.raises(ValueError, match="Claim 'claim.same' already exists"):
        decide_candidate(tmp_path, "candidate-b", "accepted", reviewer="tester")

    decisions = (tmp_path / "proposals" / "decisions.jsonl").read_text(
        encoding="utf-8"
    )
    assert '"candidate_id": "candidate-a"' in decisions
    assert '"candidate_id": "candidate-b"' not in decisions
    candidate_b = next(
        item for item in list_candidates(tmp_path) if item["candidate_id"] == "candidate-b"
    )
    assert candidate_b["decision"] == "pending"


def test_duplicate_decision_log_entries_are_rejected(tmp_path: Path) -> None:
    init_project(tmp_path, "Duplicate decision log")
    _stage(tmp_path, _candidate())
    record = {
        "candidate_id": "candidate-1",
        "decision": "accepted",
        "reviewer": "tester",
    }
    decisions = tmp_path / "proposals" / "decisions.jsonl"
    line = json.dumps(record) + "\n"
    decisions.write_text(line + line, encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate decision"):
        list_candidates(tmp_path)


def test_exception_after_decision_replace_rolls_forward_the_review(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    init_project(tmp_path, "Review rollback")
    canon_path = tmp_path / "canon" / "accepted-proposals.yaml"
    existing = {"claims": [_candidate("existing", "claim.existing")["payload"]]}
    canon_path.write_text(
        yaml.safe_dump(existing, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    before = canon_path.read_text(encoding="utf-8")
    _stage(tmp_path, _candidate("candidate-new", "claim.new"))
    original = proposals._append_decision

    def replace_then_fail(path: Path, record: dict[str, Any]) -> None:
        original(path, record)
        raise OSError("simulated post-replace failure")

    monkeypatch.setattr(proposals, "_append_decision", replace_then_fail)
    record = decide_candidate(
        tmp_path,
        "candidate-new",
        "accepted",
        reviewer="tester",
    )

    assert record["decision"] == "accepted"
    assert canon_path.read_text(encoding="utf-8") != before
    accepted = yaml.safe_load(canon_path.read_text(encoding="utf-8"))["claims"]
    assert [item["id"] for item in accepted] == ["claim.existing", "claim.new"]
    assert list_candidates(tmp_path)[0]["decision"] == "accepted"
    assert not (tmp_path / ".canongraph" / "review-transaction.json").exists()


def test_concurrent_accept_and_reject_are_serialized(tmp_path: Path) -> None:
    init_project(tmp_path, "Concurrent review")
    _stage(tmp_path, _candidate())
    barrier = threading.Barrier(2)

    def review(decision: str) -> tuple[str, str]:
        barrier.wait()
        try:
            record = decide_candidate(
                tmp_path,
                "candidate-1",
                decision,  # type: ignore[arg-type]
                reviewer=decision,
            )
        except ValueError as exc:
            return ("rejected-by-state", str(exc))
        return ("committed", record["decision"])

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(review, ["accepted", "rejected"]))

    committed = [value for status, value in results if status == "committed"]
    rejected_by_state = [value for status, value in results if status == "rejected-by-state"]
    assert len(committed) == 1
    assert len(rejected_by_state) == 1
    assert "already" in rejected_by_state[0]
    decisions = (tmp_path / "proposals" / "decisions.jsonl").read_text(
        encoding="utf-8"
    ).splitlines()
    assert len(decisions) == 1
    assert list_candidates(tmp_path)[0]["decision"] == committed[0]
    accepted_path = tmp_path / "canon" / "accepted-proposals.yaml"
    assert accepted_path.exists() is (committed[0] == "accepted")


def test_partial_review_transaction_blocks_compile_and_rolls_forward_on_review(
    tmp_path: Path,
) -> None:
    init_project(tmp_path, "Recover review")
    _stage(tmp_path, _candidate())
    candidate = list_candidates(tmp_path)[0]
    claim = ClaimDefinition.model_validate(candidate["payload"])
    canon_path = tmp_path / "canon" / "accepted-proposals.yaml"
    decisions_path = tmp_path / "proposals" / "decisions.jsonl"
    canon_after = proposals._accepted_claim_content(canon_path, claim)
    record = {
        "candidate_id": "candidate-1",
        "decision": "accepted",
        "reviewer": "tester",
        "note": "",
        "reviewed_at": "2026-08-21T00:00:00+00:00",
    }
    decisions_after = proposals._decision_content(decisions_path, record)
    transaction = {
        "schema_version": "proposal-review-transaction/v1",
        "candidate_id": "candidate-1",
        "canon_after": canon_after,
        "decisions_after": decisions_after,
    }
    journal = tmp_path / ".canongraph" / "review-transaction.json"
    proposals._atomic_write_text(
        journal,
        json.dumps(transaction, sort_keys=True) + "\n",
    )
    # Simulate termination after Canon was replaced but before the decision.
    proposals._atomic_write_text(canon_path, canon_after)

    with pytest.raises(ProjectLoadError, match="unfinished proposal review"):
        compile_project(tmp_path)

    assert list_candidates(tmp_path)[0]["decision"] == "accepted"
    assert decisions_path.read_text(encoding="utf-8") == decisions_after
    assert canon_path.read_text(encoding="utf-8") == canon_after
    assert not journal.exists()


def test_concurrent_ingest_cannot_introduce_a_duplicate_review_key(
    tmp_path: Path,
) -> None:
    init_project(tmp_path, "Concurrent ingest")
    _stage(tmp_path, _candidate("shared-candidate", "claim.first"), "first.json")
    second_fixture = tmp_path / "second.json"
    second_fixture.write_text(
        json.dumps(
            {"candidates": [_candidate("shared-candidate", "claim.second")]}
        ),
        encoding="utf-8",
    )
    barrier = threading.Barrier(2)

    def accept() -> str:
        barrier.wait()
        return decide_candidate(
            tmp_path,
            "shared-candidate",
            "accepted",
            reviewer="tester",
        )["decision"]

    def ingest() -> str:
        barrier.wait()
        try:
            run_mock_extraction(tmp_path, second_fixture)
        except ValueError as exc:
            return str(exc)
        return "unexpected success"

    with ThreadPoolExecutor(max_workers=2) as executor:
        accepted = executor.submit(accept)
        ingested = executor.submit(ingest)
        assert accepted.result() == "accepted"
        assert "Duplicate candidate_id 'shared-candidate'" in ingested.result()

    candidates = list_candidates(tmp_path)
    assert [(item["candidate_id"], item["decision"]) for item in candidates] == [
        ("shared-candidate", "accepted")
    ]


def test_conflicts_rejects_unknown_worldline(tmp_path: Path) -> None:
    init_project(tmp_path, "Worldline query")
    result = runner.invoke(
        app,
        ["conflicts", "--project", str(tmp_path), "--worldline", "missing"],
    )
    assert result.exit_code == 2
    assert "Unknown worldline: missing" in result.output


def test_build_validate_and_review_render_file_errors_as_exit_two(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build_project = tmp_path / "build-project"
    init_project(build_project, "Build error")
    shutil.rmtree(build_project / "build")
    (build_project / "build").write_text("not a directory", encoding="utf-8")
    build_result = runner.invoke(app, ["build", "--project", str(build_project)])
    assert build_result.exit_code == 2
    assert "Build failed:" in build_result.output

    validate_project = tmp_path / "validate-project"
    init_project(validate_project, "Validate error")

    def fail_compile(_root: Path):
        raise OSError("simulated read failure")

    monkeypatch.setattr(cli_module, "compile_project", fail_compile)
    validate_result = runner.invoke(app, ["validate", "--project", str(validate_project)])
    assert validate_result.exit_code == 2
    assert "Validation failed: simulated read failure" in validate_result.output

    def fail_review(*_args: object, **_kwargs: object):
        raise OSError("simulated decision write failure")

    monkeypatch.setattr(cli_module, "decide_candidate", fail_review)
    review_result = runner.invoke(
        app,
        ["review", "--project", str(validate_project), "--accept", "candidate-1"],
    )
    assert review_result.exit_code == 2
    assert "Review failed: simulated decision write failure" in review_result.output
