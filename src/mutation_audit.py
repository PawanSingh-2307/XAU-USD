"""Local append-only MT5 mutation evidence, separate from the live trading database."""
from datetime import datetime, timezone
from pathlib import Path
import json
import os
from threading import Lock

_lock = Lock()
AUDIT_PATH = Path("logs/broker-mutations.jsonl")


def append_event(correlation, phase, details):
    record = {"id": correlation, "at": datetime.now(timezone.utc).isoformat(),
              "phase": phase, **details}
    line = (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode()
    with _lock:
        AUDIT_PATH.parent.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(AUDIT_PATH, os.O_CREAT | os.O_APPEND | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
        try:
            if os.write(fd, line) != len(line):
                raise OSError("Incomplete broker audit write")
            os.fsync(fd)
        finally:
            os.close(fd)
