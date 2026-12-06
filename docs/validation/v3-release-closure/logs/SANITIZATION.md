# Evidence sanitization

The validation tree is committed to a public repository. Before the release
review, host-specific absolute paths in the *text* evidence under
`docs/validation/` were redacted in place. This is a presentation redaction,
not a change to any test, product artifact or recorded outcome.

| Placeholder | Replaced host-specific prefix |
|---|---|
| `<HOME>` | the local macOS user home directory |
| `<REPO>` | this repository's absolute checkout path |
| `<ARENA_DATA>` | the synthetic acceptance data directory |
| `<WORKSPACES>` | the configured workspace root |
| `<EXTERNAL_DISK>` | the external project/data volume |
| `<BASELINE_CHECKOUT>` | the temporary Round-2 baseline checkout |
| `<BUILD_CLONE>` | the temporary Build acceptance clone |
| `<TMP>` | OS temporary directories |

Scope and guarantees:

- Only `.log`, `.md`, `.json`, `.jsonl`, `.txt`, `.err` and `.out` files under
  `docs/validation/` were processed. Binary Office/PDF/PNG evidence was not
  modified.
- No credential, token, cookie or `Authorization` value was present; this pass
  only removes local paths.
- Command text, test names, counts, hashes of product artifacts, and
  PASS/FAIL lines are unchanged. The JSON evidence remains parseable except
  for the three files that were already JSONL-style logs with a `.json`
  suffix before this pass.
- `file-review.jsonl` records the post-sanitization blob SHA-1 and size of
  every committed file.
- **Hash-bound exemption:** the three Build evidence files
  `round2-rc14b-build-{plan,approve,verify}.json` contain the frozen
  `plan_hash` / `result_hash` over their own `repo`, `repo_realpath` and
  `git_common_dir` fields. Redacting those fields would make the recorded
  approval unverifiable. They are deliberately left byte-identical to the
  run. Their only host-specific value is the OS temporary clone path
  `/private/tmp/arena-build-apply-2ebfdd7e`, not a user home, data disk or
  credential path. `compute_plan_hash` recomputes the stored hash exactly.
- The independent reviewer was told that redaction happened and that the
  product code SHA is unchanged (`1f77ea4f57bbabe2bcd5c6df5df6bb30dee706d2`).
