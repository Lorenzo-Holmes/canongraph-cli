# Changelog

## 0.1.1 — semantic and release hardening

- Reject worldline gaps, invalid validity ranges, malformed supersession graphs,
  and ambiguous runtime values that public Schemas already reject.
- Apply supersession per worldline and preserve it in SQLite query artifacts.
- Aggregate single-value conflicts and use a sparse temporal graph, reducing
  large exact/unknown-time fixtures from quadratic graph growth to linear size.
- Make waiver re-evaluation idempotent and reject duplicate waiver keys.
- Treat committed build manifests as immutable integrity records; serialize
  proposal reviews and recover interrupted Canon/decision commits from a journal.
- Add the supported Python API, reproducible release builder, wheel resource
  smoke tests, and local GitHub Action smoke coverage.

## 0.1.0 — MVP

- Added branch-aware Canon IR and shared continuity segments.
- Added deterministic build hashing and immutable build artifacts.
- Added evidence-linked diagnostics, SQLite, SARIF, and HTML exports.
- Added exact evidence-span validation, required supporting evidence for Claims,
  and stable CG001-CG009 diagnostic fingerprints.
- Added same-time equivalence propagation and complete cross-branch reference checks.
- Added checksummed, atomically committed build artifacts and portable SQLite output.
- Bundled all nine public Draft 2020-12 JSON Schemas in the wheel.
- Added optional provider-neutral proposal and review workflow.
- Added the original Harbor-9 golden fixture.
