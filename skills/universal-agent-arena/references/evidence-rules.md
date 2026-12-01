# Evidence Rules

For each decisive finding:

1. Read the anonymous candidate's `evidence_refs`.
2. Call `arena.py verify` with the anonymous slot and finding ID.
3. Record `verified`, `rejected`, or `unresolved` with the reason.
4. Check subject, time, amount, clause text, code line, diff hunk, or test output as applicable.
5. Preserve counter-evidence and limitations.
6. Never infer missing facts beyond the supplied material.
7. Never accept worker self-reported tests as independent Build acceptance.
8. Keep raw paths, identities, CLI envelopes, and private logs out of the judge packet and final report.

If evidence cannot be located or the excerpt does not match, narrow or reject the claim. If the source is insufficient, mark unresolved and request the missing material.
