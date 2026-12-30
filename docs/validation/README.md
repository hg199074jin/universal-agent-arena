# Historical Validation Artifacts Archive

To keep the `main` branch lightweight, historical V3 release-closure logs,
phase-R runbooks, and synthetic browser/Office validation screenshots
(354 files, ~10 MB) were removed from `main` starting in `v3.1.1`.

All historical files remain permanently preserved in Git history at the
immutable release tags:

- **`v3.0.0`**: https://github.com/hg199074jin/universal-agent-arena/tree/v3.0.0/docs/validation
- **`v3.1.0`**: https://github.com/hg199074jin/universal-agent-arena/tree/v3.1.0/docs/validation

For current tests and reproducible verification commands:

- Unit/security/integration/E2E suite: `PYTHONPATH=scripts python3 -m unittest discover -s tests -t . -p 'test_*.py'`
- Long Chinese Office/PDF export artifacts (`test_s27_office_bundle.py`): set `ARENA_S27_EVIDENCE_DIR=/path/to/output` (defaults to a temporary directory).
- Seven-page browser workbench acceptance: see [`tests/browser/README.md`](../../tests/browser/README.md) (defaults to a temporary directory unless `ARENA_BROWSER_ARTIFACTS` is set).
