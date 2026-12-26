# Releasing CanonGraph

Official artifacts are built from a clean Git checkout (including no untracked
files) with a pinned backend and a fixed `SOURCE_DATE_EPOCH`.

```bash
python -m pip install -r requirements/release.txt
python scripts/build_release.py
```

The command builds both the wheel and source ZIP twice and refuses the release
if either pair differs. The source ZIP contains tracked files only. SHA-256 is
printed for both final artifacts; upload only the files written to `dist/`.

Before publishing:

1. run the full test matrix;
2. run Harbor-9 with an explicit `--as-of` date;
3. install the new wheel into an empty virtual environment;
4. validate bundled Schema resources and the CLI entry point;
5. record the printed hashes in the GitHub release notes.

`--allow-dirty` exists for local testing only. It still archives tracked files,
so untracked work is never silently included in a release source ZIP.
