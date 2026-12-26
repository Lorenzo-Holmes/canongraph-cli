# CanonGraph

**Catch continuity errors across story branches and trace each finding to its source.**

A character dies on one route. Three scenes later, a shared scene gives them a line of dialogue. CanonGraph checks each route separately and points to the claims and source passages involved.

Write canon in YAML or JSON and run the compiler offline. It generates a navigable report, a SQLite database and diagnostics for CI. Optional extraction tools can propose changes for review.

[Try Harbor-9](#quick-start) · [Read the specification](docs/SPEC.md) · [Explore the example](examples/harbor-9)

## What it checks and builds

- models shared history and divergent worldlines without copying pre-fork facts;
- keeps story time separate from narrative order and source revisions;
- validates typed entities, events, predicates, claims, and evidence spans;
- detects temporal cycles, overlapping single-value states, dead actors, destroyed-item use, branch leakage, ambiguous aliases, and stale evidence;
- writes deterministic JSON, portable SQLite, SARIF, provenance, and self-contained HTML artifacts;
- commits content-addressed builds with per-artifact SHA-256 checksums and rejects later corruption;
- supports a provider-neutral proposal and review workflow;
- works fully offline when Canon is entered as YAML or JSON.

## Quick start

Use Python 3.11 or newer in an activated virtual environment. From the repository root, run the following commands.

```bash
python -m pip install .
python -m canongraph build --project examples/harbor-9 --as-of 2026-08-20
python -m canongraph report --project examples/harbor-9
```

Harbor-9 is an intentionally inconsistent golden fixture. A successful audit
finds five errors and one warning. Use `canon init` below for a clean project.

The build is written to:

```text
examples/harbor-9/build/BUILD_HASH/
```

`manifest.json` is the build commit marker. It records every artifact hash;
re-running the same committed build reuses it byte-for-byte.

Run checks with a CI-friendly exit code:

```bash
python -m canongraph check --project YOUR_PROJECT
```

Exit code `0` means no active errors, `1` means continuity errors were found,
and `2` means the project or command input was invalid.

When waivers have expiry dates, pass an explicit evaluation date so CI remains reproducible:

```bash
python -m canongraph check --project YOUR_PROJECT --as-of 2026-08-20
```

Inspect a diagnostic:

```bash
python -m canongraph why CG005_ACTION_AFTER_DEATH --project examples/harbor-9
```

## Create a project

```bash
python -m canongraph init my-story --name "My Story"
python -m canongraph validate --project my-story
```

Authoring data lives under `canon/`; source prose lives under `sources/`. Derived caches and builds can always be regenerated.

The nine public Draft 2020-12 JSON Schemas ship inside the wheel:

```python
from canongraph.schemas import load_schema, schema_resource

schema = load_schema()
path_like = schema_resource("claims.schema.json")
```

The supported Python entry points run the same deterministic pipeline as the
CLI:

```python
from canongraph import audit_project, build_project

graph = audit_project("my-story", as_of="2026-08-20")
print(graph.build_hash, graph.error_count, graph.warning_count)

artifact_directory = build_project("my-story", as_of="2026-08-20")
```

## GitHub Actions

Use the repository's composite action after checkout:

```yaml
- uses: actions/checkout@v7
- uses: Lorenzo-Holmes/canongraph-cli@main
  with:
    project: path/to/canon-project
    as_of: "2026-08-20"
```

The action installs CanonGraph, compiles the selected project, and fails only
for active continuity errors or invalid input.

## Optional proposal workflow

The repository ships a deterministic mock provider so the proposal boundary is testable without an API key:

```bash
python -m canongraph ingest --project YOUR_PROJECT --fixture proposal-fixture.json
python -m canongraph review --project YOUR_PROJECT
python -m canongraph review --project YOUR_PROJECT --accept CANDIDATE_ID --reviewer USER
```

Accepted candidates are validated as `Claim` objects before being appended to
`canon/accepted-proposals.yaml`. Rejected and accepted decisions remain in an
append-only local decision log. Reviews are serialized across processes and
recover automatically from an interrupted two-file commit.

## Design invariants

1. AI output is a proposal, never Canon.
2. The compiler does not call a model.
3. A fact has a worldline segment, story-time validity, assertion mode, and evidence.
4. A correction supersedes or retracts a Claim instead of silently overwriting it.
5. Diagnostics include stable fingerprints and proof/evidence paths.
6. The same accepted Canon, rules, waivers, compiler version, and optional `--as-of` date produce the same build hash.

See [`docs/SPEC.md`](docs/SPEC.md), [`docs/ROADMAP.md`](docs/ROADMAP.md), [`docs/WAIVERS.md`](docs/WAIVERS.md), and the original [`examples/harbor-9`](examples/harbor-9) fixture.

## Development

```bash
python -m pip install -e ".[dev]"
pytest
```

Release artifacts are built twice with a pinned backend and compared
byte-for-byte. See [`docs/RELEASING.md`](docs/RELEASING.md).

## License

Apache-2.0.
