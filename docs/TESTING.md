# Testing strategy

CanonGraph treats semantic fixtures as the primary correctness boundary.

## Test layers

1. **Model and loader tests** reject invalid shapes, duplicate IDs, duplicate mapping keys, and conflicting definitions.
2. **Compiler tests** verify route isolation, source hashing, exact evidence locations, deterministic IR, and build hashes.
3. **Temporal and rule tests** exercise partial order, half-open intervals, branch leakage, lifecycle, item state, aliases, and evidence failures.
4. **Golden fixture tests** compile Harbor-9 and assert its exact diagnostic code multiset.
5. **Artifact tests** open the generated SQLite database and validate JSON, SARIF, provenance, and report contents.
6. **Packaging smoke tests** build a wheel and run the installed CLI against Harbor-9.

Every new rule must add at least one positive case, one clean case, and one boundary case. Model/provider upgrades must not modify accepted Canon or expected deterministic diagnostics.
