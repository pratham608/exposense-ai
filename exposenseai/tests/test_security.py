"""Phase 10 tests: security checks and the database backup.

Run from the project root with:  python -m tests.test_security
"""
import os
import sqlite3
import tempfile
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from scripts import backup_db
from services import ai_service
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import publish_service as ps
from utils.rate_limit import RateLimiter

BASE = "http://localhost:8501"
ROOT = Path(__file__).resolve().parent.parent


class FakeClock:
    """A clock the test can move forward, so no test has to wait."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def must_fail(function, *args, **kwargs):
    """The call has to be refused with an error (any of our error types)."""
    try:
        function(*args, **kwargs)
    except Exception:
        return
    raise AssertionError(f"{function.__name__} was allowed but must be refused")


def run():
    tmp = tempfile.mkdtemp()
    config.ML_ARTIFACT_DIR = Path(tmp) / "artifacts"
    config.AUTO_ANALYZE_LEADS = True
    config.NOTIFY_NEW_LEADS = False
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    # ---- 1. Rate limiter itself ----------------------------------------------------------
    clock = FakeClock()
    limiter = RateLimiter(3, 60, clock=clock)
    assert [limiter.allow("k") for _ in range(4)] == [True, True, True, False]
    assert limiter.allow("other") is True                      # keys are independent
    assert 1 <= limiter.seconds_until_free("k") <= 60
    clock.now += 61                                            # window passes
    assert limiter.allow("k") is True and limiter.seconds_until_free("k") == 0
    print("PASS: rate limiter counts per key and frees up after the window")

    # ---- 2. Login lockout -----------------------------------------------------------------
    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]
    clock = FakeClock()
    auth._login_limiter = RateLimiter(5, 900, clock=clock)

    for _ in range(4):
        must_fail(auth.login, "a@example.com", "wrong-pass1", **kw)
    assert auth.login("a@example.com", "secret123", **kw)["business_id"] == a
    for _ in range(4):                                         # success reset the counter
        must_fail(auth.login, "a@example.com", "wrong-pass1", **kw)
    assert auth.login("A@Example.com ", "secret123", **kw)["business_id"] == a
    for _ in range(5):
        must_fail(auth.login, "a@example.com", "wrong-pass1", **kw)
    try:                                                       # now locked, even if correct
        auth.login("a@example.com", "secret123", **kw)
        raise AssertionError("locked account allowed login")
    except auth.AuthError as err:
        assert "Too many failed attempts" in str(err)
    assert auth.login("b@example.com", "secret123", **kw)["business_id"] == b   # others fine
    clock.now += 901                                           # lock expires
    assert auth.login("a@example.com", "secret123", **kw)["business_id"] == a
    for _ in range(5):                                         # unknown emails are limited too
        must_fail(auth.login, "ghost@example.com", "whatever1", **kw)
    try:
        auth.login("ghost@example.com", "whatever1", **kw)
    except auth.AuthError as err:
        assert "Too many failed attempts" in str(err)
    print("PASS: login pauses after repeated wrong passwords and recovers")

    # ---- 3. Public form spam limit ------------------------------------------------------
    config.NOTIFY_NEW_LEADS = False
    fid = fs.create_form(a, "Enquiry", **kw)
    fid_b = fs.create_form(b, "Property", **kw)
    tok = ps.publish_form(a, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    tok_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    ls._submit_limiter = RateLimiter(3, 600, clock=FakeClock())

    def submit(token, n):
        return ls.submit_lead(token, {"Customer Name": f"Customer {n}",
                                      "Phone Number": f"90000000{n:02d}",
                                      "Email Address": f"c{n}@example.com"},
                              submission_token=f"tok_{n:020d}", **kw)

    lead_a = submit(tok, 1)["lead_id"]
    submit(tok, 2)
    submit(tok, 3)
    try:
        submit(tok, 4)
        raise AssertionError("spam was not limited")
    except ls.LeadError as err:
        assert "Too many submissions" in str(err)
    assert ls.count_leads(a, **kw) == 3                        # the 4th was not saved
    lead_b = submit(tok_b, 5)["lead_id"]                       # another form is unaffected
    print("PASS: one form cannot be flooded; other forms keep working")

    # ---- 4. Business A's data is out of reach for business B -------------------------------
    field_a = fs.get_form(a, fid, **kw)["fields"][0]["id"]
    snapshot = ls.get_lead(a, lead_a, **kw)
    must_fail(fs.get_form, b, fid, **kw)
    must_fail(fs.update_form_details, b, fid, "Hacked", "", **kw)
    must_fail(fs.add_field, b, fid, "Evil field", "short_text", **kw)
    must_fail(fs.update_field, b, field_a, label="Hacked", **kw)
    must_fail(fs.delete_field, b, field_a, **kw)
    must_fail(fs.delete_form, b, fid, **kw)
    must_fail(ps.publish_form, b, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)
    must_fail(ls.get_lead, b, lead_a, **kw)
    must_fail(ls.update_lead, b, lead_a, "Lost", "Done", **kw)
    must_fail(ls.add_note, b, lead_a, "spy note", **kw)
    must_fail(ai_service.analyze_lead, b, lead_a, **kw)
    must_fail(ai_service.explain_lead, b, lead_a, **kw)
    assert all(r["id"] != lead_a for r in ls.search_leads(b, **kw)["rows"])
    now_lead = ls.get_lead(a, lead_a, **kw)
    for key in ("status", "follow_up_status", "customer_name", "responses"):
        assert now_lead[key] == snapshot[key], key                      # A's lead unchanged
    with get_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM lead_notes WHERE note_text = 'spy note'"
                            ).fetchone()[0] == 0
    assert fs.get_form(a, fid, **kw)["title"] == "Enquiry"
    assert {r["id"] for r in ls.search_leads(b, **kw)["rows"]} == {lead_b}
    print("PASS: business B cannot read or change business A's forms, leads or AI data")

    # ---- 5. SQL injection and hostile text ----------------------------------------------------
    for evil in ["'; DROP TABLE leads; --", "' OR '1'='1", "%", "_", '" OR 1=1 --']:
        result = ls.search_leads(a, search=evil, **kw)
        assert result["total"] <= 3
    must_fail(ls.search_leads, a, sort_by="id; DROP TABLE leads", **kw)
    must_fail(ls.search_leads, a, sort_by="l.password", **kw)
    with get_db(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 4
    hostile = "<script>alert(1)</script>'; DROP TABLE leads; --"
    ls.add_note(a, lead_a, hostile, **kw)
    with get_db(db) as conn:
        stored = [r[0] for r in conn.execute(
            "SELECT note_text FROM lead_notes WHERE lead_id = ?", (lead_a,))]
        assert any(hostile in text for text in stored)                 # stored as plain text
        assert conn.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 4
    print("PASS: injection attempts are harmless; hostile text is stored as plain text")

    # ---- 6. Passwords and tokens -------------------------------------------------------------------
    with get_db(db) as conn:
        hashes = [r[0] for r in conn.execute("SELECT password_hash FROM users")]
    assert all(h != "secret123" and h.startswith("$2") for h in hashes)
    assert len(set(hashes)) == 2                                       # salted: same password,
    for weak in ["short1", "onlyletters", "12345678", "x" * 80 + "1"]:   # different hashes
        must_fail(auth.register_business_owner, f"{weak[:5]}@example.com", weak,
                  "Shop", "Jewellery", db_path=db)
    assert ps.resolve_token("AAAAAAAAAAA", db_path=db) is None          # guessed token
    assert len(tok) >= 10                                              # random, not a counter
    print("PASS: passwords are salted hashes; weak passwords refused; tokens unguessable")

    # ---- 7. Project hygiene ----------------------------------------------------------------------------
    # encoding="utf-8" is needed on Windows: the views contain emoji, and Windows
    # would otherwise read files with its old default encoding (cp1252) and crash.
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ".env" in gitignore and "data/*.db" in gitignore
    for path in (ROOT / "views").glob("*.py"):
        assert "unsafe_allow_html=True" not in path.read_text(encoding="utf-8"), path.name
    print("PASS: .env and database are git-ignored; no view renders raw HTML")

    # ---- 8. Backup --------------------------------------------------------------------------------------
    backups = Path(tmp) / "backups"
    first = backup_db.backup(db_path=db, backup_dir=backups)
    assert first.exists()
    copy = sqlite3.connect(first)
    assert copy.execute("SELECT COUNT(*) FROM leads").fetchone()[0] == 4
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    copy.close()
    for index in range(3):                                             # make older files
        (backups / f"exposenseai_2020010{index}_000000.db").write_bytes(b"old")
    backup_db.backup(db_path=db, backup_dir=backups, keep=2)
    assert len(list(backups.glob("exposenseai_*.db"))) == 2            # only newest 2 kept
    must_fail(backup_db.backup, db_path=os.path.join(tmp, "missing.db"), backup_dir=backups)
    print("PASS: backup is a valid copy and old backups are cleaned up")

    print("\nAll Phase 10 security tests passed.")


if __name__ == "__main__":
    run()
