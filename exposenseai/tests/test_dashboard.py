"""Phase 6 tests: dashboard queries, filters, sorting, status updates, notes.

Run from the project root with:  python -m tests.test_dashboard

The AI tables are empty until Phase 7, so this test inserts a few AI result
rows by hand (test fixtures only) to prove the dashboard reads them correctly.
"""
import os
import tempfile
from datetime import date
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import publish_service as ps

BASE = "http://localhost:8501"


def expect_error(error_class, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except error_class as err:
        return err
    raise AssertionError(f"{func.__name__} should have raised {error_class.__name__}")


def run():
    config.AUTO_ANALYZE_LEADS = False    # this test checks Phase 5/6 logic only
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]

    fid = fs.create_form(a, "Enquiry", **kw)
    token = ps.publish_form(a, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    fid_b = fs.create_form(b, "Property", **kw)
    token_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]

    def submit(tok, name, phone, email, intent=None, n=[0]):
        n[0] += 1
        answers = {"Customer Name": name, "Phone Number": phone, "Email Address": email}
        if intent:
            answers["What are you looking for?"] = intent
        return ls.submit_lead(tok, answers, submission_token=f"tok_{n[0]:020d}", **kw)["lead_id"]

    asha = submit(token, "Asha Verma", "9876543210", "asha@example.com", "Engagement")
    ravi = submit(token, "Ravi Kumar", "9123456780", "ravi@example.com", "Gifting")
    meena = submit(token, "Meena Shah", "9000011111", "meena@example.com", "Engagement")
    zoya = submit(token, "Zoya 50%_Off", "9000022222", "zoya@example.com")
    other = submit(token_b, "Other Biz Customer", "9555500000", "o@example.com")

    # Spread the creation times (stored in UTC) and add fixture AI results
    with get_db(db) as conn:
        for lid, ts in ((asha, "2026-11-10 20:00:00"), (ravi, "2026-11-11 10:00:00"),
                        (meena, "2026-11-12 10:00:00"), (zoya, "2026-11-13 10:00:00")):
            conn.execute("UPDATE leads SET created_at = ? WHERE id = ?", (ts, lid))
        for lid, score, cat, prob in ((asha, 90.0, "Hot", 0.8), (ravi, 55.0, "Warm", 0.4),
                                      (meena, 20.0, "Cold", 0.1)):
            conn.execute("INSERT INTO lead_ai_insights (lead_id, lead_score, lead_category, "
                         "conversion_probability, model_version) VALUES (?,?,?,?, 'test')",
                         (lid, score, cat, prob))
        # a newer insight for Ravi must replace the older one on the dashboard
        conn.execute("INSERT INTO lead_ai_insights (lead_id, lead_score, lead_category, "
                     "conversion_probability, model_version) VALUES (?,?,?,?, 'test2')",
                     (ravi, 75.0, "Hot", 0.6))

    def names(**filters):
        return [r["customer_name"] for r in ls.search_leads(a, **filters, **kw)["rows"]]

    # 1. Overview cards: real counts, unscored kept separate
    ov = ls.get_overview(a, **kw)
    assert ov == {"total": 4, "hot": 2, "warm": 0, "cold": 1, "unscored": 1,
                  "new": 4, "pending_follow_ups": 4}, ov
    assert ls.get_overview(b, **kw)["total"] == 1
    print("PASS: overview counts (latest AI result per lead, unscored separate)")

    # 2. Default order = newest first; local time is UTC+5:30
    res = ls.search_leads(a, **kw)
    assert res["total"] == 4 and names() == ["Zoya 50%_Off", "Meena Shah", "Ravi Kumar", "Asha Verma"]
    assert res["rows"][-1]["created_local"] == "2026-11-11 01:30:00"   # 20:00 UTC -> next day IST
    print("PASS: default sort and IST conversion")

    # 3. Search (name, phone with spaces, email, intent, literal % and _)
    assert names(search="asha") == ["Asha Verma"]
    assert names(search="98765 43210") == ["Asha Verma"]
    assert names(search="RAVI@EXAMPLE") == ["Ravi Kumar"]
    assert names(search="gifting") == ["Ravi Kumar"]
    assert names(search="50%_") == ["Zoya 50%_Off"]
    assert names(search="%") == ["Zoya 50%_Off"]                 # % is not a wildcard
    assert names(search="' OR 1=1 --") == []                     # injection attempt is harmless
    print("PASS: search works and is injection-safe")

    # 4. Filters
    assert names(categories=["Hot"]) == ["Ravi Kumar", "Asha Verma"]
    assert names(categories=["Not scored"]) == ["Zoya 50%_Off"]
    assert sorted(names(categories=["Cold", "Not scored"])) == ["Meena Shah", "Zoya 50%_Off"]
    assert sorted(names(intents=["Engagement"])) == ["Asha Verma", "Meena Shah"]
    assert names(statuses=["Contacted"]) == []
    assert names(follow_ups=["Pending"]) and names(follow_ups=["Done"]) == []
    # date filter uses IST dates: Asha (20:00 UTC on 10th) is the 11th in India
    assert names(date_from=date(2026, 11, 11), date_to=date(2026, 11, 11)) == ["Ravi Kumar", "Asha Verma"]
    assert names(date_from=date(2026, 11, 13)) == ["Zoya 50%_Off"]
    assert names(date_to=date(2026, 11, 10)) == []
    assert names(categories=["Hot"], intents=["Engagement"]) == ["Asha Verma"]   # filters combine
    expect_error(ls.LeadError, ls.search_leads, a, categories=["Boiling"], **kw)
    expect_error(ls.LeadError, ls.search_leads, a, statuses=["x'; DROP TABLE leads;--"], **kw)
    print("PASS: category / intent / status / follow-up / date filters (and combinations)")

    # 5. Sorting (scores: Asha 90, Ravi 75 (latest), Meena 20, Zoya none -> always last)
    assert names(sort_by="Lead Score", descending=True) == ["Asha Verma", "Ravi Kumar", "Meena Shah", "Zoya 50%_Off"]
    assert names(sort_by="Lead Score", descending=False) == ["Meena Shah", "Ravi Kumar", "Asha Verma", "Zoya 50%_Off"]
    assert names(sort_by="Customer Name", descending=False) == ["Asha Verma", "Meena Shah", "Ravi Kumar", "Zoya 50%_Off"]
    assert names(sort_by="Conversion Probability")[0] == "Asha Verma"
    expect_error(ls.LeadError, ls.search_leads, a, sort_by="id; DROP TABLE leads", **kw)
    print("PASS: sorting (empty scores last, column names whitelisted)")

    # 6. Pagination and export-all
    p1 = ls.search_leads(a, page=1, page_size=3, **kw)
    p2 = ls.search_leads(a, page=2, page_size=3, **kw)
    assert p1["total"] == 4 and len(p1["rows"]) == 3 and len(p2["rows"]) == 1
    assert len(ls.search_leads(a, page_size=None, **kw)["rows"]) == 4
    print("PASS: pagination")

    # 7. Isolation between businesses
    assert "Other Biz Customer" not in names(search="Other")
    assert ls.search_leads(b, **kw)["total"] == 1
    assert ls.list_intents(a, **kw) == ["Engagement", "Gifting"] and ls.list_intents(b, **kw) == []
    expect_error(ls.LeadError, ls.update_lead, a, other, "Contacted", "Done", **kw)
    expect_error(ls.LeadError, ls.add_note, a, other, "hello", **kw)
    expect_error(ls.LeadError, ls.get_lead, a, other, **kw)
    assert ls.list_notes(a, other, **kw) == []
    print("PASS: one business cannot see or change another's leads")

    # 8. Lead detail includes the newest AI result
    detail = ls.get_lead(a, ravi, **kw)
    assert detail["insight"]["lead_score"] == 75.0 and detail["created_local"] == "2026-11-11 15:30:00"
    assert ls.get_lead(a, zoya, **kw)["insight"] is None
    print("PASS: lead detail with latest AI insight")

    # 9. Update status / follow-up
    ls.update_lead(a, ravi, "Contacted", "Done", date(2026, 12, 5), **kw)
    d = ls.get_lead(a, ravi, **kw)
    assert (d["status"], d["follow_up_status"], d["follow_up_date"]) == ("Contacted", "Done", "2026-12-05")
    ls.update_lead(a, ravi, "Follow-up", "Pending", None, **kw)
    assert ls.get_lead(a, ravi, **kw)["follow_up_date"] is None
    ls.update_lead(a, asha, "Converted", "Pending", "2026-12-01", **kw)
    ov = ls.get_overview(a, **kw)
    assert ov["new"] == 2 and ov["pending_follow_ups"] == 3     # Ravi, Meena, Zoya (Converted Asha no longer counts)
    expect_error(ls.LeadError, ls.update_lead, a, ravi, "Hacked", "Done", **kw)
    expect_error(ls.LeadError, ls.update_lead, a, ravi, "New", "Maybe", **kw)
    expect_error(ls.LeadError, ls.update_lead, a, ravi, "New", "Done", "not-a-date", **kw)
    assert names(statuses=["Converted"]) == ["Asha Verma"]
    print("PASS: status/follow-up updates, validation and overview effects")

    # 10. Internal notes
    n1 = ls.add_note(a, ravi, "  Called, wants a catalogue  ", **kw)
    n2 = ls.add_note(a, ravi, "Visiting on Sunday", **kw)
    notes = ls.list_notes(a, ravi, **kw)
    assert [n["note_text"] for n in notes] == ["Visiting on Sunday", "Called, wants a catalogue"]
    expect_error(ls.LeadError, ls.add_note, a, ravi, "   ", **kw)
    expect_error(ls.LeadError, ls.add_note, a, ravi, "x" * 2001, **kw)
    expect_error(ls.LeadError, ls.delete_note, b, n1, **kw)          # other business cannot delete
    ls.delete_note(a, n1, **kw)
    assert [n["id"] for n in ls.list_notes(a, ravi, **kw)] == [n2]
    print("PASS: internal notes (add, list, delete, isolation)")

    print("\nAll Phase 6 tests passed.")


if __name__ == "__main__":
    run()
