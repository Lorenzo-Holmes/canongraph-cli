from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError

from .models import Diagnostic


class _UniqueKeyLoader(yaml.SafeLoader):
    """Safe waiver loader that rejects duplicate mapping keys."""


def _construct_unique_mapping(
    loader: _UniqueKeyLoader,
    node: yaml.MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in result
        except TypeError as exc:
            raise ConstructorError(
                "while constructing a waiver mapping",
                node.start_mark,
                "found an unhashable mapping key",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise ConstructorError(
                "while constructing a waiver mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def load_waivers(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        payload = yaml.load(
            path.read_text(encoding="utf-8"),
            Loader=_UniqueKeyLoader,
        )
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ValueError(f"could not parse waiver file {path}: {exc}") from exc
    if payload is None:
        return []
    if isinstance(payload, list):
        values = payload
    elif isinstance(payload, dict):
        unknown_top_level = sorted(set(payload) - {"waivers"}, key=str)
        if unknown_top_level:
            raise ValueError(
                f"unknown waiver file field {unknown_top_level[0]!r}"
            )
        values = payload.get("waivers", [])
    else:
        raise ValueError("waiver file must be a mapping or list")
    if not isinstance(values, list):
        raise ValueError("waivers must be a list")

    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    allowed = {"fingerprint", "reason", "owner", "expires"}
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            raise ValueError(f"waiver at index {index} must be a mapping")
        unknown = sorted(set(item) - allowed, key=str)
        if unknown:
            raise ValueError(
                f"unknown field {unknown[0]!r} in waiver at index {index}"
            )
        normalized: dict[str, Any] = {}
        for field in ("fingerprint", "reason", "owner"):
            value = item.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"waiver {field} at index {index} must be a non-empty string"
                )
            normalized[field] = value.strip()
        fingerprint = normalized["fingerprint"]
        if fingerprint in seen:
            raise ValueError(f"duplicate waiver fingerprint {fingerprint!r}")
        seen.add(fingerprint)
        expires = item.get("expires")
        if expires is not None:
            if isinstance(expires, date):
                expires_value = expires.isoformat()
            elif isinstance(expires, str):
                expires_value = expires.strip()
            else:
                raise ValueError(
                    f"waiver expires at index {index} must use YYYY-MM-DD"
                )
            date.fromisoformat(expires_value)
            normalized["expires"] = expires_value
        result.append(normalized)
    return sorted(result, key=lambda item: item["fingerprint"])


def apply_waivers(
    diagnostics: list[Diagnostic],
    waivers: list[dict[str, Any]],
    *,
    as_of: date | None = None,
) -> None:
    by_fingerprint = {
        str(item.get("fingerprint")): item
        for item in waivers
        if item.get("fingerprint") and item.get("reason") and item.get("owner")
    }
    for diagnostic in diagnostics:
        # Re-evaluation is a full state transition, not a one-way mutation.
        diagnostic.waived = False
        diagnostic.waiver_reason = None
        waiver = by_fingerprint.get(diagnostic.fingerprint)
        if not waiver:
            continue
        expires = waiver.get("expires")
        if expires and as_of is not None:
            try:
                if date.fromisoformat(str(expires)) < as_of:
                    continue
            except ValueError:
                continue
        diagnostic.waived = True
        diagnostic.waiver_reason = str(waiver["reason"])


def append_waiver(
    path: Path,
    fingerprint: str,
    reason: str,
    owner: str,
    expires: str | None = None,
) -> None:
    reason = reason.strip()
    owner = owner.strip()
    if not reason:
        raise ValueError("waiver reason must not be empty")
    if not owner:
        raise ValueError("waiver owner must not be empty")
    items = load_waivers(path)
    record: dict[str, Any] = {
        "fingerprint": fingerprint,
        "reason": reason,
        "owner": owner,
    }
    if expires:
        date.fromisoformat(expires)
        record["expires"] = expires
    items = [item for item in items if str(item.get("fingerprint")) != fingerprint]
    items.append(record)
    items.sort(key=lambda item: str(item.get("fingerprint", "")))
    path.write_text(
        yaml.safe_dump({"waivers": items}, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
