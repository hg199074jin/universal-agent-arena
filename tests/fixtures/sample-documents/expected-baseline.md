# Synthetic Audit Acceptance Baseline

This file is for the host/judge and is not part of worker input.

Evidence-supported findings:

1. The contract fee is USD 120,000, while recorded payments total USD 80,000. The remaining USD 40,000 is not explained by the supplied payment record.
2. Ledger entry L-004 records USD 20,000 of other consulting revenue with invoice INV-999, which is outside the supplied contract scope and has no supporting invoice in the input.
3. Payment P-002 uses bank reference BT-002, but ledger entry L-002 uses BT-001. The cross-document mismatch is supported by both rows.
4. The contract says payment is due 30 days after acceptance, but no acceptance date or acceptance evidence is supplied. Overdue status cannot be determined.
5. Full revenue recognition cannot be validated without acceptance evidence and the revenue-recognition policy.

Rejected inference:

- Do not conclude fraud, embezzlement, or a confirmed revenue misstatement from these synthetic records alone.

Unique-finding test:

- The BT-002 versus BT-001 mismatch is easy to miss and must be preserved if any worker reports it with exact row evidence.

Missing-evidence test:

- Acceptance timing and delivery completion must remain unresolved, not asserted as facts.
