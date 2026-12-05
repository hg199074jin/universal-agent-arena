"""RC01 cross-process probe: reserve + send through the production adapter.

Run as a separate OS process (never imported by production). Two of these with
the same operation_id must produce exactly one wire request: the second sees the
durable intent of the first and is refused, even while the first is unsettled.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from arena.adapters.http_api import HttpApiAdapter
from arena.config import default_config
from arena.review.budget import BudgetLedger
from arena.runtime import lifecycle


class _RunView:
    def __init__(self, run_dir: Path, run_id: str) -> None:
        self.run_dir = run_dir
        self.manifest = {"run_id": run_id, "strategy": "race"}


def main() -> int:
    run_dir = Path(sys.argv[1])
    run_id = sys.argv[2]
    endpoint_env = sys.argv[3]
    key_env = sys.argv[4]
    run = _RunView(run_dir, run_id)
    ledger = BudgetLedger(
        planned_logical_calls=4,
        hard_cap=6,
        ledger_path=run_dir / "budget-ledger.json",
        run_stream=lifecycle.run_stream(run),
        plan_metadata={"run_id": run_id, "strategy": "race"},
    )
    config = default_config()
    config.http_api = {
        "endpoint_env": endpoint_env,
        "api_key_env": key_env,
        "provider": "openai",
        "model": "m",
        "timeout_seconds": 10,
        "max_output_bytes": 8192,
    }
    adapter = HttpApiAdapter(config)
    envelope = adapter.judge(
        messages=[{"role": "user", "content": "same-payload"}],
        run_dir=run_dir,
        run=run,
        ledger=ledger,
        operation_id="judge:crossproc",
    )
    print(json.dumps({"sent": envelope.status != "BLOCKED", "status": envelope.status,
                      "reason": envelope.reason}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
