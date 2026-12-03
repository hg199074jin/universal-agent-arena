#!/usr/bin/env python3
"""P01 PoC helper: append N events to a stream from an independent process."""
import sys
from pathlib import Path

from arena.runtime.events import append

stream = Path(sys.argv[1])
count = int(sys.argv[2])
worker = sys.argv[3]

for index in range(count):
    append(stream, "WORKER_TELEMETRY", {"worker": worker, "step": index})
print("done", flush=True)
