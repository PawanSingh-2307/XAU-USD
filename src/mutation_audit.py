"""Local append-only MT5 mutation evidence, separate from the live trading database."""
from datetime import datetime, timezone
import json
import os
from threading import Lock

_lock = Lock()
_verified = {}
AUDIT_PATH = None


def journal_path():
    from src.config_loader import config
    state = config.live_state_directory
    return AUDIT_PATH or state.parent / config.trading.mode.lower() / "broker-mutations.jsonl"


def append_event(correlation, phase, details):
    import sqlite3
    path = journal_path()
    with _lock:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # SQLite serializes appenders across processes, releasing the lock on exit/crash.
        try:
            guard = sqlite3.connect(str(path) + ".guard", timeout=5)
        except sqlite3.Error as exc:
            raise OSError("Cannot open broker journal guard") from exc
        try:
            guard.execute("BEGIN IMMEDIATE")
            allowed = {"mode", "expires_at", "request_id", "account", "operation", "retcode", "order", "deal", "volume", "price"}
            facts = {k: details[k] for k in details.keys() & allowed}
            if "request" in details:
                request = details["request"]
                keys = {"action", "position", "order", "symbol", "type", "volume", "price", "sl", "tp", "deviation", "magic"}
                facts["request"] = {k: request[k] for k in request.keys() & keys}
            record = {"id": correlation, "at": datetime.now(timezone.utc).isoformat(),
                      "phase": phase, **facts}
            line = (json.dumps(record, separators=(",", ":"), allow_nan=False) + "\n").encode()
            fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
            try:
                stat = os.fstat(fd)
                identity = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
                if stat.st_size and _verified.get(path) != identity:
                    os.lseek(fd, 0, os.SEEK_SET)
                    with os.fdopen(os.dup(fd), "rb") as previous:
                        for item in previous:
                            if not item.endswith(b"\n"):
                                raise OSError("Torn broker journal; preserve for recovery")
                            row = json.loads(item)
                            if not isinstance(row, dict) or not {"id", "at", "phase"} <= row.keys():
                                raise ValueError("Invalid broker journal record")
                if os.write(fd, line) != len(line):
                    raise OSError("Incomplete broker audit write")
                os.fsync(fd)
                stat = os.fstat(fd)
                _verified[path] = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns)
            finally:
                os.close(fd)
        except sqlite3.Error as exc:
            raise OSError("Cannot serialize broker journal append") from exc
        finally:
            guard.close()
