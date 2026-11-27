"""Offline SQLite backup and verification. Never overwrite an existing journal."""
import argparse
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile


def readonly(path: Path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def verify(path: Path) -> None:
    with closing(readonly(path)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("SQLite integrity check failed")
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"order_requests", "app_settings"} <= tables:
            raise ValueError("Not an initialized trading journal")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Journal contains broken foreign keys")


def backup(source: Path, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(destination)
    # Write privately, validate, then publish without replacing another backup.
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        copy = Path(scratch) / "snapshot.db"
        with closing(readonly(source)) as old, closing(sqlite3.connect(copy)) as new:
            old.backup(new)
        verify(copy)
        os.link(copy, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    check = sub.add_parser("verify")
    check.add_argument("source", type=Path)
    save = sub.add_parser("backup")
    save.add_argument("source", type=Path)
    save.add_argument("destination", type=Path)
    restore = sub.add_parser("restore", help="Validate backup and restore into a new destination only")
    restore.add_argument("source", type=Path)
    restore.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.action == "verify":
        verify(args.source)
    else:
        backup(args.source, args.destination)
