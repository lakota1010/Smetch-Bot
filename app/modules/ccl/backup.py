"""SQLite online backup, including committed WAL state. No Discord login."""

import argparse
import os
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument(
        "--source", type=Path, default=Path(os.getenv("DATABASE_PATH", "data/player_names.db"))
    )
    args = parser.parse_args()
    if args.destination.exists():
        raise SystemExit("Destination exists; choose a new backup filename.")
    args.destination.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(args.source.resolve().as_uri() + "?mode=ro", uri=True)
    destination = sqlite3.connect(args.destination)
    try:
        source.backup(destination)
        if destination.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise SystemExit("Backup integrity check failed.")
    finally:
        destination.close()
        source.close()
    print(f"Created and verified {args.destination}")


if __name__ == "__main__":
    main()
