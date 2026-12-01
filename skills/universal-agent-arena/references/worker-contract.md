# Worker Contract

Workers receive the same read-only `TASK.md` and independent cwd. They must:

1. Read `TASK.md` and complete only that task.
2. Write `output/result.json` as the authoritative business result.
3. Read `worker-result.schema.json` and use `schema_version: "1.0"` with its required fields.
4. Cite evidence with `relative_path`, `locator`, and `excerpt_or_value`.
5. Separate facts, inferences, and risks; disclose limitations and counter-evidence.
6. For Build, include `changed_files` and `tests` with `self_reported: true`.
7. Return a short final message; the CLI envelope is not the business result.

Workers must not access credentials, the network, sibling workspaces, the run root, the main worktree, or private runner files. They must not push, merge, deploy, or modify global configuration.
