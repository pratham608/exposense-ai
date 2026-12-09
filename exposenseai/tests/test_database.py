"""Phase 1 test: schema creation and foreign-key enforcement.

Run from the project root with:  python -m tests.test_database
"""
import os
import sqlite3
import tempfile

from database.connection import get_db
from database.schema import EXPECTED_TABLES, init_db, list_tables


def run():
    # Use a throwaway database so we never touch real data
    temp_path = os.path.join(tempfile.mkdtemp(), "test.db")
    init_db(temp_path)

    # Test 1: all tables exist
    tables = set(list_tables(temp_path))
    missing = set(EXPECTED_TABLES) - tables
    assert not missing, f"Missing tables: {missing}"
    print(f"PASS: all {len(EXPECTED_TABLES)} tables were created")

    # Test 2: a business with a non-existent user must be rejected
    rejected = False
    try:
        with get_db(temp_path) as conn:
            conn.execute(
                "INSERT INTO businesses (user_id, business_name, category) "
                "VALUES (999, 'Ghost Shop', 'Jewellery')"
            )
    except sqlite3.IntegrityError:
        rejected = True
    assert rejected, "Foreign keys are NOT being enforced"
    print("PASS: foreign keys are enforced")

    # Test 3: running init_db twice must not break anything
    init_db(temp_path)
    print("PASS: init_db can be run repeatedly")

    print("\nAll Phase 1 tests passed.")


if __name__ == "__main__":
    run()
