# Task Brief Template

Freeze this file before starting workers.

```markdown
# Task

## Objective
<one concrete outcome>

## Inputs
<relative files or approved source description>

## Acceptance Criteria
- <observable criterion>
- <observable criterion>

## Workspace
- Document: read input/, write output/result.json and optional output/report.md.
- Build: modify only the supplied worktree; include changed_files and tests in result.json.

## Output Contract
Read `worker-result.schema.json` and write output/result.json using schema_version 1.0 and the fields in that schema.
Evidence refs must be relative, locator-specific, and quoted exactly.
Do not access the network, credentials, sibling workers, the run root, or the main worktree.
Do not push, merge, deploy, or request artifact review.
```
