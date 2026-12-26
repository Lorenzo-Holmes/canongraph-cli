from __future__ import annotations

import errno
import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from io import BufferedRandom
from pathlib import Path
from typing import Any, Iterator, Literal

import yaml
from pydantic import TypeAdapter, ValidationError

from .ai.mock import MockProvider
from .ai.protocol import ExtractionRequest
from .loader import load_project_definition
from .models import ClaimDefinition, Identifier
from .paths import ProjectPaths


_CANDIDATE_ID = TypeAdapter(Identifier)
_REVIEW_TRANSACTION = "review-transaction.json"


def _canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def run_mock_extraction(root: Path, fixture: Path | None = None) -> Path:
    paths = ProjectPaths(root)
    paths.ensure()
    provider = MockProvider(fixture)
    request = ExtractionRequest(task="extract_claims.v1", source_revision_id="workspace", spans=())
    result = provider.generate(request, output_schema={})
    payload = {
        "schema_version": "proposal-run/v1",
        "provider": result.provider,
        "model": result.model,
        "model_revision": result.model_revision,
        "raw_response_hash": result.raw_response_hash,
        "candidates": result.structured_output.get("candidates", []),
    }
    digest = hashlib.sha256(_canonical_json(payload)).hexdigest()[:16]
    target = paths.proposals / f"run-{digest}.json"
    content = (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
            allow_nan=False,
        )
        + "\n"
    )
    with _review_lock(paths):
        _recover_review_transaction(paths)
        existing = _list_candidates_unlocked(paths)
        if target.exists():
            if target.read_text(encoding="utf-8") != content:
                raise ValueError(f"Proposal run hash collision at {target.name}")
            return target
        incoming = _proposal_candidates(target.name, payload)
        existing_ids = {item["candidate_id"] for item in existing}
        duplicate = next(
            (
                item["candidate_id"]
                for item in incoming
                if item["candidate_id"] in existing_ids
            ),
            None,
        )
        if duplicate is not None:
            raise ValueError(
                f"Duplicate candidate_id {duplicate!r} in new proposal run {target.name}"
            )
        _atomic_write_text(target, content)
    return target


def list_candidates(root: Path) -> list[dict[str, Any]]:
    paths = ProjectPaths(root)
    paths.ensure()
    with _review_lock(paths):
        _recover_review_transaction(paths)
        return _list_candidates_unlocked(paths)


def _list_candidates_unlocked(paths: ProjectPaths) -> list[dict[str, Any]]:
    decisions = _load_decisions(paths.proposals / "decisions.jsonl")
    candidates: list[dict[str, Any]] = []
    candidate_origins: dict[str, str] = {}
    for proposal_file in sorted(paths.proposals.glob("run-*.json")):
        payload = json.loads(proposal_file.read_text(encoding="utf-8"))
        for index, candidate in enumerate(
            _proposal_candidates(proposal_file.name, payload)
        ):
            candidate_id = candidate["candidate_id"]
            previous = candidate_origins.get(candidate_id)
            if previous is not None:
                raise ValueError(
                    f"Duplicate candidate_id {candidate_id!r} in {previous} and "
                    f"{proposal_file.name} at index {index}"
                )
            candidate_origins[candidate_id] = f"{proposal_file.name} at index {index}"
            candidate["candidate_id"] = candidate_id
            candidate["proposal_file"] = proposal_file.name
            candidate["decision"] = decisions.get(candidate_id, {}).get("decision", "pending")
            candidates.append(candidate)
    return candidates


def _proposal_candidates(
    proposal_file_name: str,
    payload: Any,
) -> list[dict[str, Any]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates", []), list):
        raise ValueError(f"Proposal run {proposal_file_name} must contain a candidates list")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(payload.get("candidates", [])):
        if not isinstance(raw, dict):
            raise ValueError(
                f"Candidate in {proposal_file_name} at index {index} must be an object"
            )
        candidate = dict(raw)
        if "candidate_id" in candidate:
            raw_candidate_id = candidate["candidate_id"]
            if not isinstance(raw_candidate_id, str):
                raise ValueError(
                    f"Empty or invalid candidate_id in {proposal_file_name} at index {index}"
                )
            try:
                candidate_id = _CANDIDATE_ID.validate_python(raw_candidate_id)
            except ValidationError as exc:
                raise ValueError(
                    f"Empty or invalid candidate_id in {proposal_file_name} at index {index}"
                ) from exc
        else:
            candidate_id = hashlib.sha256(
                _canonical_json(
                    {"file": proposal_file_name, "index": index, "raw": raw}
                )
            ).hexdigest()[:16]
        if candidate_id in seen:
            raise ValueError(
                f"Duplicate candidate_id {candidate_id!r} in {proposal_file_name}"
            )
        seen.add(candidate_id)
        candidate["candidate_id"] = candidate_id
        result.append(candidate)
    return result


def decide_candidate(
    root: Path,
    candidate_id: str,
    decision: Literal["accepted", "rejected"],
    reviewer: str,
    note: str = "",
) -> dict[str, Any]:
    paths = ProjectPaths(root)
    paths.ensure()
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise ValueError("Reviewer must not be empty")
    reviewer = reviewer.strip()
    if decision not in {"accepted", "rejected"}:
        raise ValueError(f"Invalid candidate decision: {decision!r}")
    with _review_lock(paths):
        _recover_review_transaction(paths)
        candidate = next(
            (
                item
                for item in _list_candidates_unlocked(paths)
                if item["candidate_id"] == candidate_id
            ),
            None,
        )
        if candidate is None:
            raise ValueError(f"Unknown candidate: {candidate_id}")
        if candidate.get("decision") != "pending":
            raise ValueError(
                f"Candidate {candidate_id!r} is already {candidate.get('decision')}"
            )

        canon_path = paths.canon / "accepted-proposals.yaml"
        claim: ClaimDefinition | None = None
        canon_after: str | None = None
        if decision == "accepted":
            payload = candidate.get("payload", candidate)
            payload = {
                key: value
                for key, value in payload.items()
                if key not in {"candidate_id", "proposal_file", "decision", "kind"}
            }
            # Enforce the standard JSON data model at the human-review boundary,
            # not only when the resulting Canon is compiled later.
            _canonical_json(payload)
            claim = ClaimDefinition.model_validate(payload)
            if any(
                existing.id == claim.id
                for existing in load_project_definition(root).claims
            ):
                raise ValueError(f"Claim {claim.id!r} already exists in Canon")
            canon_after = _accepted_claim_content(canon_path, claim)

        record = {
            "candidate_id": candidate_id,
            "decision": decision,
            "reviewer": reviewer,
            "note": note,
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        }
        decisions_path = paths.proposals / "decisions.jsonl"
        decisions_after = _decision_content(decisions_path, record)
        transaction = {
            "schema_version": "proposal-review-transaction/v1",
            "candidate_id": candidate_id,
            "canon_after": canon_after,
            "decisions_after": decisions_after,
        }
        _atomic_write_text(
            _review_transaction_path(paths),
            json.dumps(
                transaction,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n",
        )
        try:
            if claim is not None:
                _append_accepted_claim(canon_path, claim)
            _append_decision(decisions_path, record)
            _finish_review_transaction(paths)
        except Exception:
            # The durable intent makes roll-forward unambiguous even when an
            # atomic replace succeeded immediately before a wrapper raised.
            _recover_review_transaction(paths)
        return record


def _load_decisions(path: Path) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    if not path.exists():
        return result
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        if line.strip():
            item = json.loads(line)
            if not isinstance(item, dict):
                raise ValueError(f"Decision at line {line_number} must be a JSON object")
            candidate_id = item.get("candidate_id")
            if not isinstance(candidate_id, str):
                raise ValueError(f"Decision at line {line_number} has an invalid candidate_id")
            try:
                candidate_id = _CANDIDATE_ID.validate_python(candidate_id)
            except ValidationError as exc:
                raise ValueError(
                    f"Decision at line {line_number} has an invalid candidate_id"
                ) from exc
            if candidate_id in result:
                raise ValueError(f"Duplicate decision for candidate_id {candidate_id!r}")
            if item.get("decision") not in {"accepted", "rejected"}:
                raise ValueError(
                    f"Decision at line {line_number} has an invalid decision value"
                )
            if not isinstance(item.get("reviewer"), str) or not item["reviewer"].strip():
                raise ValueError(f"Decision at line {line_number} has an invalid reviewer")
            result[candidate_id] = item
    return result


def _append_accepted_claim(path: Path, claim: ClaimDefinition) -> bool:
    _atomic_write_text(path, _accepted_claim_content(path, claim))
    return True


def _accepted_claim_content(path: Path, claim: ClaimDefinition) -> str:
    existing: dict[str, Any] = {}
    if path.exists():
        existing = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    claims = list(existing.get("claims", []))
    if any(item.get("id") == claim.id for item in claims):
        raise ValueError(f"Claim {claim.id!r} already exists in accepted proposals")
    claims.append(claim.model_dump(mode="json", by_alias=True, exclude_none=True))
    return yaml.safe_dump(
        {"claims": claims},
        allow_unicode=True,
        sort_keys=False,
    )


def _append_decision(path: Path, record: dict[str, Any]) -> None:
    _atomic_write_text(path, _decision_content(path, record))


def _decision_content(path: Path, record: dict[str, Any]) -> str:
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    line = json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n"
    return existing + line


def _review_transaction_path(paths: ProjectPaths) -> Path:
    return paths.work / _REVIEW_TRANSACTION


def _load_review_transaction(path: Path) -> dict[str, str | None]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"Could not read proposal review transaction {path}: {exc}") from exc
    if not isinstance(value, dict) or set(value) != {
        "schema_version",
        "candidate_id",
        "canon_after",
        "decisions_after",
    }:
        raise ValueError(f"Invalid proposal review transaction: {path}")
    if value.get("schema_version") != "proposal-review-transaction/v1":
        raise ValueError(f"Unsupported proposal review transaction: {path}")
    candidate_id = value.get("candidate_id")
    canon_after = value.get("canon_after")
    decisions_after = value.get("decisions_after")
    if (
        not isinstance(candidate_id, str)
        or (canon_after is not None and not isinstance(canon_after, str))
        or not isinstance(decisions_after, str)
    ):
        raise ValueError(f"Invalid proposal review transaction values: {path}")
    return {
        "candidate_id": candidate_id,
        "canon_after": canon_after,
        "decisions_after": decisions_after,
    }


def _recover_review_transaction(paths: ProjectPaths) -> None:
    transaction_path = _review_transaction_path(paths)
    if not transaction_path.exists():
        return
    transaction = _load_review_transaction(transaction_path)
    canon_after = transaction["canon_after"]
    decisions_after = transaction["decisions_after"]
    assert canon_after is None or isinstance(canon_after, str)
    assert isinstance(decisions_after, str)
    if canon_after is not None:
        _atomic_write_text(paths.canon / "accepted-proposals.yaml", canon_after)
    _atomic_write_text(paths.proposals / "decisions.jsonl", decisions_after)
    _finish_review_transaction(paths)


def _finish_review_transaction(paths: ProjectPaths) -> None:
    transaction_path = _review_transaction_path(paths)
    transaction_path.unlink(missing_ok=True)
    _fsync_directory(transaction_path.parent)


@contextmanager
def _review_lock(paths: ProjectPaths) -> Iterator[None]:
    """Serialize review state transitions across threads and processes."""

    paths.work.mkdir(parents=True, exist_ok=True)
    lock_path = paths.work / "proposal-review.lock"
    with lock_path.open("a+b") as handle:
        _lock_file(handle)
        try:
            yield
        finally:
            _unlock_file(handle)


def _lock_file(handle: BufferedRandom) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
            os.fsync(handle.fileno())
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)


def _unlock_file(handle: BufferedRandom) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return

    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _atomic_write_text(path: Path, content: str) -> None:
    """Replace *path* only after its complete new contents are durable."""

    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
        _fsync_directory(path.parent)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary_path.unlink(missing_ok=True)
        raise


def _fsync_directory(path: Path) -> None:
    """Persist directory entry changes where the platform exposes that API."""

    if os.name == "nt":
        return
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError as exc:
        unsupported = {
            errno.EINVAL,
            getattr(errno, "ENOTSUP", errno.EINVAL),
            getattr(errno, "EOPNOTSUPP", errno.EINVAL),
        }
        if exc.errno in unsupported:
            return
        raise
    try:
        try:
            os.fsync(descriptor)
        except OSError as exc:
            unsupported = {
                errno.EINVAL,
                getattr(errno, "ENOTSUP", errno.EINVAL),
                getattr(errno, "EOPNOTSUPP", errno.EINVAL),
            }
            if exc.errno not in unsupported:
                raise
    finally:
        os.close(descriptor)
