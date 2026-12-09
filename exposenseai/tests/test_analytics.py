"""Phase 10 tests: analytics are calculated from real records, per business.

Run from the project root with:  python -m tests.test_analytics
"""
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from services import analytics_service as an
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import publish_service as ps

BASE = "http://localhost:8501"
INTENT = "What are you looking for?"


def run():
    tmp = tempfile.mkdtemp()
    config.ML_ARTIFACT_DIR = Path(tmp) / "artifacts"
    config.AUTO_ANALYZE_LEADS = True
    config.NOTIFY_NEW_LEADS = False
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]

    # ---- 1. A business with no leads: zeros, no crash ----------------------------
    empty = an.get_analytics(a, **kw)
    assert empty["total_enquiries"] == 0 and empty["intents"] == [] and empty["products"] == []
    assert empty["conversion"]["actual_rate"] is None
    assert empty["conversion"]["avg_estimated_probability"] is None
    assert len(empty["trend"]) == 30 and all(n == 0 for _, n in empty["trend"])
    assert an.report_rows(empty)                       # report works on empty data
    print("PASS: empty business gives zeros, not errors")

    # ---- build real data ------------------------------------------------------------
    fid = fs.create_form(a, "Enquiry", **kw)
    fs.add_field(a, fid, "Message", "long_text", **kw)
    token = ps.publish_form(a, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    fid2 = fs.create_form(a, "Festival Form", **kw)
    token2 = ps.publish_form(a, fid2, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    fid_b = fs.create_form(b, "Property", **kw)
    token_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]

    def submit(tok, n, intent=None, message=None):
        answers = {"Customer Name": f"Customer {n}", "Phone Number": f"90000000{n:02d}",
                   "Email Address": f"c{n}@example.com"}
        if intent:
            answers[INTENT] = intent
        if message:
            answers["Message"] = message
        return ls.submit_lead(tok, answers, submission_token=f"tok_{n:020d}", **kw)["lead_id"]

    l1 = submit(token, 1, "Engagement", "looking for a diamond ring and a gold chain")
    l2 = submit(token, 2, "Engagement", "need a ring")
    l3 = submit(token, 3, "Gifting")
    l4 = submit(token2, 4)                               # no intent chosen
    l5 = submit(token2, 5, "Gifting")
    other = submit(token_b, 6)

    # Put leads on known LOCAL days. Local = UTC + 330 minutes, so use 12:00 UTC.
    now = datetime(2026, 11, 21, 12, 0, tzinfo=timezone.utc)      # local date 2026-11-21
    days_ago = {l1: 0, l2: 0, l3: 3, l4: 40, l5: 1}               # l4 is outside 30 days
    with get_db(db) as conn:
        for lead_id, d in days_ago.items():
            stamp = (now - timedelta(days=d)).strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("UPDATE leads SET created_at = ? WHERE id = ?", (stamp, lead_id))
        # a late-evening UTC lead belongs to the NEXT local day (IST)
        conn.execute("UPDATE leads SET created_at = ? WHERE id = ?",
                     ("2026-11-20 20:00:00", l3))          # 01:30 local on 21 Nov
    ls.update_lead(a, l1, "Converted", "Done", **kw)
    ls.update_lead(a, l2, "Contacted", "Pending", "2026-11-10", **kw)    # overdue
    ls.update_lead(a, l5, "New", "Pending", "2026-12-25", **kw)          # pending, future
    ls.add_note(a, l3, "customer wants a necklace", **kw)

    data = an.get_analytics(a, days=30, now=now, **kw)

    # ---- 2. Totals, intents, forms, sources ----------------------------------------
    assert data["total_enquiries"] == 5
    assert dict(data["intents"]) == {"Engagement": 2, "Gifting": 2, "Not selected": 1}
    assert data["intents"][0][1] == 2                                    # sorted, biggest first
    assert dict(data["forms"]) == {"Enquiry": 3, "Festival Form": 2}
    assert dict(data["sources"]) == {"QR Code": 5}
    print("PASS: totals, selected intents, forms and sources match the records")

    # ---- 3. Trend: local days, zero-filled, window respected --------------------------
    trend = dict(data["trend"])
    assert len(data["trend"]) == 30 and data["trend"][-1][0] == "2026-11-21"
    assert trend["2026-11-21"] == 3        # l1, l2 and l3 (20:00 UTC = next local day)
    assert trend["2026-11-20"] == 1        # l5
    assert sum(trend.values()) == 4 == data["period_enquiries"]    # l4 is 40 days old
    assert an.get_analytics(a, days=60, now=now, **kw)["period_enquiries"] == 5
    print("PASS: trend uses local days, fills empty days and respects the period")

    # ---- 4. Hot / Warm / Cold + status ---------------------------------------------------
    assert sum(data["categories"].values()) == 5
    assert data["categories"]["Not scored"] == 0       # auto-analysis scored every lead
    assert data["statuses"] == {"New": 3, "Contacted": 1, "Follow-up": 0,
                                "Converted": 1, "Lost": 0}
    with get_db(db) as conn:                           # recount straight from the table
        for cat in ("Hot", "Warm", "Cold"):
            n = conn.execute(
                "SELECT COUNT(*) FROM leads l JOIN lead_ai_insights i ON i.id = "
                "(SELECT MAX(id) FROM lead_ai_insights WHERE lead_id = l.id) "
                "WHERE l.business_id = ? AND i.lead_category = ?", (a, cat)).fetchone()[0]
            assert data["categories"][cat] == n, cat
    print("PASS: category and status counts equal a direct count of the database")

    # ---- 5. Follow-ups --------------------------------------------------------------------
    # pending = Pending follow-up on leads not Converted/Lost: l2, l3, l4, l5
    assert data["pending_follow_ups"] == 4
    assert data["overdue_follow_ups"] == 1             # only l2 has a past date
    print("PASS: pending and overdue follow-ups")

    # ---- 6. Products (NLP over real text, once per lead) ------------------------------------
    products = dict(data["products"])
    assert products["ring"] == 2 and products["diamond"] == 1
    assert products["gold"] == 1 and products["necklace"] == 1
    print("PASS: product interests are found in notes and customer answers")

    # ---- 7. Conversion: actual vs estimate -----------------------------------------------------
    conv = data["conversion"]
    assert conv["converted"] == 1 and abs(conv["actual_rate"] - 0.2) < 1e-9
    assert conv["scored_leads"] == 5 and 0 <= conv["avg_estimated_probability"] <= 1
    assert conv["open_scored_leads"] == 4
    assert 0 <= conv["expected_conversions_open"] <= 4
    with get_db(db) as conn:
        rows = conn.execute(
            "SELECT i.conversion_probability FROM leads l JOIN lead_ai_insights i ON "
            "i.id = (SELECT MAX(id) FROM lead_ai_insights WHERE lead_id = l.id) "
            "WHERE l.business_id = ? AND l.status NOT IN ('Converted', 'Lost')",
            (a,)).fetchall()
    assert abs(conv["expected_conversions_open"] - sum(r[0] for r in rows)) < 1e-9
    print("PASS: conversion numbers (actual and estimated) match the records")

    # ---- 8. Isolation -------------------------------------------------------------------------
    other_data = an.get_analytics(b, now=now, **kw)
    assert other_data["total_enquiries"] == 1
    assert other_data["forms"] == [("Property", 1)] and other_data["products"] == []
    assert "Engagement" not in dict(other_data["intents"])
    print("PASS: each business sees only its own analytics")

    # ---- 9. Report ---------------------------------------------------------------------------
    report = an.report_rows(data)
    assert ("Summary", "Total enquiries", 5) in report
    assert ("Conversion (actual)", "Marked Converted", 1) in report
    assert any(r[0] == "Conversion (demo-model estimate)" for r in report)
    print("PASS: CSV report rows")

    print("\nAll Phase 10 analytics tests passed.")


if __name__ == "__main__":
    run()
