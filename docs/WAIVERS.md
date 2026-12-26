# Diagnostic waivers

Waivers are exact, auditable exceptions keyed by a diagnostic fingerprint. Each record requires:

```yaml
waivers:
  - fingerprint: 64_HEX_CHARACTERS
    reason: Intentional unresolved mystery
    owner: narrative-team
    expires: 2026-12-31
```

CanonGraph never supports a blanket rule-code suppression in v0. A changed proof, Claim set, event set, worldline, or evidence set produces a new fingerprint and therefore requires a new decision.

Waiver YAML rejects duplicate mapping keys. Applying waivers always recomputes each diagnostic's waiver state from the supplied records and evaluation date, so re-evaluating the same in-memory diagnostic set cannot retain an earlier waiver accidentally.

Expiry evaluation is an explicit build input rather than the machine clock:

```bash
canon check --project . --as-of 2026-08-20
```

This date is included in the normalized build metadata and build hash. Omitting `--as-of` keeps expiry as metadata and applies the waiver, which preserves byte-for-byte reproducibility independent of wall-clock time.
