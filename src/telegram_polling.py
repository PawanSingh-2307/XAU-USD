"""One OS-backed polling lease per token, shared across modes and releases."""
from hashlib import sha256
import sqlite3


def claim(directory, token):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    key = sha256(token.encode("utf-8")).hexdigest()
    db = sqlite3.connect(directory / (key + ".sqlite3"), timeout=0)
    try:
        db.execute("BEGIN IMMEDIATE")
    except sqlite3.Error as exc:
        db.close()
        if getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_BUSY:
            return None
        raise
    return db  # Closing or process death releases the transaction; never unlink a live lock.
