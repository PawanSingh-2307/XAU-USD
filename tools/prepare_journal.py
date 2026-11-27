"""Migrate a verified SQLite backup to a NEW destination. Never edit the source."""
import argparse
from pathlib import Path
import tempfile
from tools.database_backup import backup
from src.database_manager import DatabaseManager


def prepare(source, destination, identity, reviewed):
    if destination.exists():
        raise FileExistsError(destination)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        copy = Path(temp) / "prepared.db"
        backup(source, copy)
        db = DatabaseManager("sqlite:///" + copy.resolve().as_posix())
        try:
            db.create_tables()
            db.bind_demo_journal(*identity, operator_verified_legacy=reviewed)
        finally:
            db.close()
        # Use the SQLite backup API to include any WAL pages.
        backup(copy, destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--login", required=True, type=int)
    parser.add_argument("--server", required=True)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--magic", required=True, type=int)
    args = parser.parse_args()
    phrase = "I reconciled this DEMO ledger with the terminal"
    if input(f"Type '{phrase}' after independent reconciliation: ") != phrase:
        parser.error("Operator confirmation missing")
    prepare(args.source, args.destination, (args.login, args.server, args.symbol, args.magic), True)
