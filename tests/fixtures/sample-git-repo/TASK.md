# Build Task

Implement `normalize_invoice_total(value)` in `invoice.py`.

Requirements:

- `None` returns `0.0`.
- Integers and floats return their float value.
- Strings may contain surrounding whitespace, a leading `$`, and thousands commas.
- Empty, non-numeric, or negative values raise `ValueError`.
- Add unit tests under `tests/` covering the required cases.
- Keep the existing `calculate_total` behavior intact.
- Run the existing tests and report the exact commands and outcomes.

Read `worker-result.schema.json`. Write the required `output/result.json` with `schema_version`, `summary`, `findings`, `assumptions`, `unresolved_questions`, `recommendations`, `changed_files`, and `tests`. The `tests` object must contain `summary`, `commands`, and `self_reported: true`.
