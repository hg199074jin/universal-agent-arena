# Judge Rubric

Score evidence, not popularity.

## Document / Audit

- Evidence sufficiency and traceability: 30
- Factual and professional accuracy: 25
- Issue coverage: 20
- Applicable rules and boundary awareness: 15
- Clarity and actionable recommendations: 10

## Build

- Tests and acceptance results: 30
- Functional correctness and edge coverage: 25
- Architecture and maintainability: 20
- Scope and regression risk: 15
- Documentation and delivery completeness: 10

Directly reject or heavily penalize fabricated evidence/tests/law, modified inputs, wrong task baseline, material factual errors, security defects, assumptions presented as facts, or concealed failures.

Quorum:

- 0 valid: `FAILED_NO_VALID_CANDIDATE`, no formal judge.
- 1 valid: `DEGRADED_SINGLE_CANDIDATE`, evidence review only, no ranking.
- 2+: anonymous comparison allowed; missing workers remain `PARTIAL_QUORUM`.

A unique finding with sufficient evidence may survive even if every other worker missed it. Unanimity never substitutes for evidence.
