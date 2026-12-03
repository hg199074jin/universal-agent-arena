#!/usr/bin/env python3
"""P01 PoC helper: hold the stream lock until killed (for OS-release evidence)."""
import sys
import time
from pathlib import Path

from arena.runtime.locks import StreamWriteLock

with StreamWriteLock(Path(sys.argv[1]), timeout=5):
    print("locked", flush=True)
    time.sleep(60)
