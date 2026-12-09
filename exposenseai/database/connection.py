"""Database connection helper for SQLite."""
import sqlite3
from contextlib import contextmanager

from config import DB_PATH


def create_connection(db_path=None):
    """Open a SQLite connection.

    - row_factory lets us read columns by name: row["email"]
    - foreign_keys must be switched on for EVERY connection in SQLite,
      otherwise table relationships are not enforced.
    """
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def get_db(db_path=None):
    """Use as:  with get_db() as conn: ...

    Commits automatically on success, rolls back on error,
    and always closes the connection.
    """
    conn = create_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
