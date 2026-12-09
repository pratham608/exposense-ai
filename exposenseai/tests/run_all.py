"""Run every test file, one after the other (Phase 10).

From the project root:   python -m tests.run_all
Each test file runs in its own Python process, so they cannot disturb each other.
Exit code 0 = everything passed.
"""
import subprocess
import sys
from pathlib import Path

TESTS = [
    "test_database", "test_auth", "test_forms", "test_publish", "test_leads",
    "test_dashboard", "test_ai", "test_recommender", "test_notifications",
    "test_analytics", "test_security",
]


def main():
    root = Path(__file__).resolve().parent.parent
    failed = []
    for name in TESTS:
        print(f"\n=== {name} ===", flush=True)
        result = subprocess.run([sys.executable, "-m", f"tests.{name}"], cwd=root)
        if result.returncode != 0:
            failed.append(name)
    print("\n" + "=" * 40)
    if failed:
        print("FAILED:", ", ".join(failed))
        sys.exit(1)
    print(f"All {len(TESTS)} test files passed.")


if __name__ == "__main__":
    main()
