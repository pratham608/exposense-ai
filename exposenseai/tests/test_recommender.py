"""Phase 8 tests: next best action engine and its integration.

Run from the project root with:  python -m tests.test_recommender
"""
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from ml import recommender as rec
from services import ai_service
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import publish_service as ps

BASE = "http://localhost:8501"
TODAY = date(2026, 11, 21)


def feats(**over):
    """A neutral feature set; each test changes only what it needs."""
    base = dict(completeness=0.8, intent_selected=1, has_budget=0, has_date=0,
                note_count=0, nlp_intent=0.5, days_since_added=1.0, contacted=0)
    base.update(over)
    return base


def pick(status="New", category="Warm", score=55, prob=0.4, has_text=False,
         interests=None, follow_status="Pending", follow_date=None, **f):
    return rec.recommend(
        status=status, category=category, score=score, probability=prob,
        features=feats(**f), has_text=has_text, product_interests=interests or [],
        follow_up_status=follow_status, follow_up_date=follow_date, today=TODAY)


def run():
    tmp = tempfile.mkdtemp()
    config.ML_ARTIFACT_DIR = Path(tmp) / "artifacts"      # keep real models untouched
    config.AUTO_ANALYZE_LEADS = True
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    # 1. Every rule, in priority order -------------------------------------
    for status in ("Converted", "Lost"):
        assert pick(status=status, category="Hot")[0] == rec.NO_ACTION
    assert pick(follow_date="2026-11-21")[0] == rec.FOLLOW_UP          # due today
    assert pick(follow_date="2026-11-01")[0] == rec.FOLLOW_UP          # overdue
    assert pick(follow_date="2026-11-30")[0] == rec.SEND_CATALOGUE      # future date: not due
    assert pick(follow_date="2026-11-01", follow_status="Done")[0] == rec.SEND_CATALOGUE
    assert pick(category="Hot", score=85, has_text=True, nlp_intent=0.1)[0] == rec.SHARE_INFO
    assert pick(category="Hot", score=85, has_budget=1)[0] == rec.SCHEDULE_DEMO
    assert pick(category="Hot", score=85, has_text=True, nlp_intent=0.9)[0] == rec.SCHEDULE_DEMO
    assert pick(category="Hot", score=85)[0] == rec.FOLLOW_UP          # hot, no signals
    assert pick(category="Cold", score=20, completeness=0.2)[0] == rec.REQUEST_INFO
    assert pick(category="Cold", score=20, completeness=0.2, has_budget=1)[0] != rec.REQUEST_INFO
    assert pick(category="Warm", interests=["ring"])[0] == rec.SHARE_INFO
    assert pick(status="Contacted", category="Hot", score=80, contacted=1)[0] == rec.SCHEDULE_DEMO
    assert pick(status="Contacted", category="Warm", contacted=1, days_since_added=12)[0] == rec.FOLLOW_UP
    assert pick(category="Warm")[0] == rec.SEND_CATALOGUE
    assert pick(category="Cold", score=20)[0] == rec.SEND_CATALOGUE
    assert pick(status="Contacted", category="Cold", score=20, contacted=1,
                interests=["gold"])[0] == rec.SHARE_INFO               # default rule
    print("PASS: every rule recommends the expected action")

    # 2. The explanation quotes the lead's real numbers ----------------------
    action, reason = pick(category="Hot", score=85.4, prob=0.62, has_budget=1)
    assert "85" in reason and "62%" in reason and "Hot" in reason and "budget" in reason
    assert all(a in rec.ACTIONS for a in
               (pick(category=c, status=s)[0] for c in ("Hot", "Warm", "Cold")
                for s in ("New", "Contacted", "Follow-up", "Converted", "Lost")))
    assert len(rec.RULE_DESCRIPTIONS) == 11
    print("PASS: explanations use real numbers; only known actions are produced")

    # 3. End to end with real leads ----------------------------------------
    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]
    fid = fs.create_form(a, "Enquiry", **kw)
    fs.add_field(a, fid, "Budget", "number", **kw)
    fs.add_field(a, fid, "Visit Date", "date", **kw)
    fs.add_field(a, fid, "Message", "long_text", **kw)
    token = ps.publish_form(a, fid, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    fid_b = fs.create_form(b, "Property", **kw)
    token_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]

    def submit(tok, n, **answers):
        base = {"Customer Name": f"Customer {n}", "Phone Number": f"90000000{n:02d}",
                "Email Address": f"c{n}@example.com"}
        return ls.submit_lead(tok, {**base, **answers}, submission_token=f"tok_{n:020d}", **kw)["lead_id"]

    def newest(lead_id, biz=a):
        return ls.get_lead(biz, lead_id, **kw)["insight"]

    rich = submit(token, 1, **{"What are you looking for?": "Engagement", "Budget": 200000.0,
                               "Visit Date": datetime.now().date(),
                               "Message": "I want to buy an engagement ring, ready to pay"})
    bare = submit(token, 2)
    other = submit(token_b, 3)

    ins_rich, ins_bare = newest(rich), newest(bare)
    assert ins_rich["next_best_action"] == rec.SCHEDULE_DEMO, ins_rich["next_best_action"]
    assert ins_rich["action_reason"] and "Hot" in ins_rich["action_reason"]
    assert ins_bare["next_best_action"] in (rec.REQUEST_INFO, rec.SEND_CATALOGUE)
    assert ins_bare["next_best_action"] != ins_rich["next_best_action"]
    print("PASS: new leads get a real next best action and reason automatically")

    # 4. Changes in the lead change the recommendation -------------------------
    ls.add_note(a, bare, "not interested anymore, too expensive, just browsing", **kw)
    assert newest(bare)["next_best_action"] == rec.SHARE_INFO           # hesitant text
    ls.update_lead(a, rich, "Converted", "Done", **kw)
    assert newest(rich)["next_best_action"] == rec.NO_ACTION
    ls.update_lead(a, rich, "Contacted", "Pending", date.today() - timedelta(days=1), **kw)
    assert newest(rich)["next_best_action"] == rec.FOLLOW_UP            # overdue follow-up
    assert "due" in newest(rich)["action_reason"]
    print("PASS: notes, status and follow-up date change the recommendation")

    # 5. Identical re-analysis adds no row; the explain screen has the action -
    with get_db(db) as conn:
        before = conn.execute("SELECT COUNT(*) FROM lead_ai_insights WHERE lead_id = ?",
                              (rich,)).fetchone()[0]
    assert ai_service.analyze_lead(a, rich, **kw)["saved"] is False
    with get_db(db) as conn:
        after = conn.execute("SELECT COUNT(*) FROM lead_ai_insights WHERE lead_id = ?",
                             (rich,)).fetchone()[0]
    assert before == after
    exp = ai_service.explain_lead(a, rich, **kw)
    assert exp["next_best_action"] == newest(rich)["next_best_action"]
    print("PASS: no duplicate rows; explanation matches the saved action")

    # 6. Leads analysed in Phase 7 (no action yet) are picked up by bulk analysis
    with get_db(db) as conn:
        conn.execute("UPDATE lead_ai_insights SET next_best_action = NULL, "
                     "action_reason = NULL")
    assert ls.count_needs_analysis(a, **kw) == 2
    assert ls.get_overview(a, **kw)["unscored"] == 0
    assert ai_service.analyze_leads(a, only_unscored=True, **kw) == {"analyzed": 2, "failed": 0}
    assert ls.count_needs_analysis(a, **kw) == 0
    assert ls.count_needs_analysis(b, **kw) == 1     # B untouched by A's bulk run
    print("PASS: old Phase 7 leads get their action through bulk analysis")

    # 7. Dashboard data: table column, summary, isolation ----------------------
    rows = ls.search_leads(a, **kw)["rows"]
    assert all(r["next_best_action"] for r in rows)
    summary = dict(ls.get_action_summary(a, **kw))
    open_leads = [r for r in rows if r["status"] not in ("Converted", "Lost")]
    assert sum(summary.values()) == len(open_leads) == 2
    ls.update_lead(a, bare, "Lost", "Not Needed", **kw)
    assert sum(dict(ls.get_action_summary(a, **kw)).values()) == 1     # closed leads excluded
    assert ls.get_action_summary(b, **kw) == []                          # B not analysed yet
    ai_service.analyze_leads(b, only_unscored=True, **kw)
    assert sum(dict(ls.get_action_summary(b, **kw)).values()) == 1      # only B's own lead
    assert all(r["id"] == other for r in ls.search_leads(b, **kw)["rows"])
    print("PASS: table column, action summary and business isolation")

    print("\nAll Phase 8 tests passed.")


if __name__ == "__main__":
    run()
