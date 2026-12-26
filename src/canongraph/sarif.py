from __future__ import annotations

from typing import Any

from .models import CompiledGraph, Diagnostic
from .version import __version__


def to_sarif(graph: CompiledGraph) -> dict[str, Any]:
    """Convert diagnostics into deterministic SARIF 2.1.0."""

    rule_codes = sorted({diagnostic.code for diagnostic in graph.diagnostics})
    rules = [
        {
            "id": code,
            "name": code,
            "shortDescription": {"text": _rule_title(code)},
            "defaultConfiguration": {
                "level": _sarif_level(
                    next(item.severity for item in graph.diagnostics if item.code == code)
                )
            },
        }
        for code in rule_codes
    ]
    results = [_result(graph, item) for item in graph.diagnostics]
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "CanonGraph",
                        "semanticVersion": __version__,
                        "rules": rules,
                    }
                },
                "automationDetails": {"id": f"canongraph/{graph.build_hash}"},
                "results": results,
            }
        ],
    }


def _result(graph: CompiledGraph, diagnostic: Diagnostic) -> dict[str, Any]:
    result: dict[str, Any] = {
        "ruleId": diagnostic.code,
        "level": _sarif_level(diagnostic.severity),
        "message": {"text": diagnostic.message},
        "partialFingerprints": {"primaryLocationLineHash": diagnostic.fingerprint},
        "properties": {
            "worldline": diagnostic.worldline,
            "claims": diagnostic.claims,
            "events": diagnostic.events,
            "proof": diagnostic.proof,
        },
    }
    location = _first_location(graph, diagnostic)
    if location:
        result["locations"] = [location]
    if diagnostic.waived:
        result["suppressions"] = [
            {"kind": "external", "justification": diagnostic.waiver_reason or "Waived"}
        ]
    return result


def _first_location(graph: CompiledGraph, diagnostic: Diagnostic) -> dict[str, Any] | None:
    for span_id in diagnostic.evidence:
        span = graph.evidence_spans.get(span_id)
        if not span:
            continue
        revision = graph.source_revisions.get(span.source_id)
        uri = revision.path if revision else span.source_id
        return {
            "physicalLocation": {
                "artifactLocation": {"uri": uri, "uriBaseId": "%SRCROOT%"},
                "region": {"startLine": span.line_start, "endLine": span.line_end},
            }
        }
    return None


def _sarif_level(severity: str) -> str:
    return {"error": "error", "warning": "warning", "note": "note"}.get(severity, "warning")


def _rule_title(code: str) -> str:
    return code.split("_", 1)[1].replace("_", " ").title() if "_" in code else code


__all__ = ["to_sarif"]
