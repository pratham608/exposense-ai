"""Make a safe backup copy of the SQLite database (Phase 10).

Run from the project root:   python -m scripts.backup_db
Optional:                    python -m scripts.backup_db --keep 10

Uses SQLite's own backup function, so the copy is consistent even while the
app is running (a plain file copy could catch the database half-written).
Backups are saved in the backups/ folder as exposenseai_YYYYMMDD_HHMMSS.db.
Remember: the database contains customer data, keep backups private.
"""
import argparse
import sqlite3
from datetime import datetime
from pathlib import Path

import config


def backup(db_path=None, backup_dir=None, keep=None):
    """Create a backup. Returns the path of the new file."""
    source = Path(db_path or config.DB_PATH)
    if not source.exists():
        raise FileNotFoundError(f"Database not found: {source}")
    folder = Path(backup_dir or config.BASE_DIR / "backups")
    folder.mkdir(parents=True, exist_ok=True)

    target = folder / f"exposenseai_{datetime.now():%Y%m%d_%H%M%S}.db"
    src = sqlite3.connect(source)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    if keep:                                    # delete the oldest backups
        old = sorted(folder.glob("exposenseai_*.db"))[:-keep]
        for path in old:
            path.unlink()
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Back up the ExpoSenseAI database.")
    parser.add_argument("--keep", type=int, default=None,
                        help="keep only the newest N backups")
    args = parser.parse_args()
    print(f"Backup saved: {backup(keep=args.keep)}")
