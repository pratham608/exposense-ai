"""Phase 5 tests: public form lead capture.

Run from the project root with:  python -m tests.test_leads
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
SUB1 = "sub_token_AAAAAAAAAAAA"      # well-formed submission tokens (16+ chars)
SUB2 = "sub_token_BBBBBBBBBBBB"
SUB3 = "sub_token_CCCCCCCCCCCC"


def expect_error(error_class, func, *args, **kwargs):
    try:
        func(*args, **kwargs)
    except error_class as err:
        return err
    raise AssertionError(f"{func.__name__} should have raised {error_class.__name__}")


def good_answers(**extra):
    answers = {"Customer Name": "Asha Verma", "Phone Number": "+91 98765-43210",
               "Email Address": "ASHA@Example.com",
               "What are you looking for?": "Engagement"}
    answers.update(extra)
    return answers


def run():
    config.AUTO_ANALYZE_LEADS = False    # this test checks Phase 5/6 logic only
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "test.db")
    qr_dir = Path(tmp) / "qr"
    init_db(db)
    kw = dict(db_path=db)
    pkw = dict(base_url=BASE, qr_dir=qr_dir, db_path=db)

    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", db_path=db)
    a, b = A["business_id"], B["business_id"]

    # Form for business A with custom fields of several types
    fid = fs.create_form(a, "Diwali Enquiry", **kw)
    fs.add_field(a, fid, "Budget", "number", **kw)
    fs.add_field(a, fid, "Visit Date", "date", **kw)
    fs.add_field(a, fid, "Notes", "long_text", **kw)
    fs.add_field(a, fid, "Metal", "checkbox", options=["Gold", "Silver", "Platinum"], **kw)
    fs.add_field(a, fid, "Referral", "radio", is_required=True,
                 options=["Friend", "Instagram"], **kw)
    token = ps.publish_form(a, fid, **pkw)["token"]

    # 1. Successful submission: lead saved for the right business/form/version
    res = ls.submit_lead(token, good_answers(
        **{"Budget": 150000.0, "Visit Date": date(2026, 12, 1),
           "Notes": "  Looking for a ring  ", "Metal": ["Platinum", "Gold"],
           "Referral": "Friend"}), submission_token=SUB1, **kw)
    assert res["duplicate"] is False and res["business_name"] == "Shine Jewels"
    lead = ls.get_lead(a, res["lead_id"], **kw)
    assert lead["business_id"] == a and lead["form_id"] == fid
    assert lead["customer_name"] == "Asha Verma"
    assert lead["phone"] == "+919876543210"           # cleaned
    assert lead["email"] == "asha@example.com"        # lower-cased
    assert lead["selected_intent"] == "Engagement"
    assert lead["created_at"] and lead["status"] == "New" and lead["source"] == "QR Code"
    answers = dict(lead["responses"])
    assert answers == {"Budget": "150000", "Visit Date": "2026-12-01",
                       "Notes": "Looking for a ring", "Metal": "Gold, Platinum",
                       "Referral": "Friend"}
    print("PASS: valid submission saved (business, form, version, intent, timestamp, custom answers)")

    # 2. Required fields and bad values: ALL problems reported together
    err = expect_error(ls.LeadValidationError, ls.submit_lead, token,
                       {"Customer Name": "", "Phone Number": "abc",
                        "Email Address": "not-an-email",
                        "What are you looking for?": "Hacked Option",
                        "Referral": None}, **kw)
    text = " ".join(err.errors)
    assert "'Customer Name' is required" in text and "valid phone" in text
    assert "valid email" in text and "valid option" in text and "'Referral' is required" in text
    assert ls.count_leads(a, **kw) == 1
    print("PASS: missing/invalid answers are rejected, nothing saved")

    # 3. Optional fields may stay empty; the intent may be left empty too
    res2 = ls.submit_lead(token, {"Customer Name": "Ravi", "Phone Number": "9123456780",
                                  "Email Address": "ravi@example.com", "Referral": "Instagram"},
                          submission_token=SUB2, **kw)
    lead2 = ls.get_lead(a, res2["lead_id"], **kw)
    assert lead2["selected_intent"] is None and dict(lead2["responses"]) == {"Referral": "Instagram"}
    print("PASS: optional fields can be empty")

    # 4. Same submission token twice -> no second lead
    again = ls.submit_lead(token, good_answers(Referral="Friend"), submission_token=SUB1, **kw)
    assert again["duplicate"] is True and again["lead_id"] == res["lead_id"]
    assert ls.count_leads(a, **kw) == 2
    print("PASS: double submit with the same token creates only one lead")

    # 5. Page refreshed (new token) but same phone+email within the window -> duplicate
    refreshed = ls.submit_lead(token, good_answers(Referral="Friend"), submission_token=SUB3, **kw)
    assert refreshed["duplicate"] is True and ls.count_leads(a, **kw) == 2
    # ...but an old identical lead (outside the window) is allowed again
    with get_db(db) as conn:
        conn.execute("UPDATE leads SET created_at = datetime('now', '-1 day')")
    later = ls.submit_lead(token, good_answers(Referral="Friend"),
                           submission_token="sub_token_DDDDDDDDDDDD", **kw)
    assert later["duplicate"] is False and ls.count_leads(a, **kw) == 3
    print("PASS: quick re-submission is blocked, a later genuine one is accepted")

    # 6. Invalid, outdated and archived links are refused
    expect_error(ls.LeadError, ls.submit_lead, "no-such-token", good_answers(), **kw)
    expect_error(ls.LeadError, ls.submit_lead, "", good_answers(), **kw)
    fs.add_field(a, fid, "City", "short_text", **kw)
    new_token = ps.publish_form(a, fid, **pkw)["token"]       # republish -> v2
    err = expect_error(ls.LeadError, ls.submit_lead, token, good_answers(Referral="Friend"), **kw)
    assert "no longer accepting" in str(err)
    ok = ls.submit_lead(new_token, good_answers(Referral="Friend", City="Delhi"),
                        submission_token="sub_token_EEEEEEEEEEEE", **kw)
    assert ls.get_lead(a, ok["lead_id"], **kw)["version_number"] == 2
    ps.archive_form(a, fid, db_path=db)
    expect_error(ls.LeadError, ls.submit_lead, new_token, good_answers(), **kw)
    print("PASS: unknown, outdated (old QR) and archived links are refused; v2 leads record version 2")

    # 7. Data isolation: the lead goes to the token's business only
    fid_b = fs.create_form(b, "Property Enquiry", **kw)
    token_b = ps.publish_form(b, fid_b, **pkw)["token"]
    rb = ls.submit_lead(token_b, {"Customer Name": "Meena", "Phone Number": "9000000001",
                                  "Email Address": "meena@example.com"},
                        submission_token="sub_token_FFFFFFFFFFFF", **kw)
    assert ls.count_leads(b, **kw) == 1 and ls.count_leads(a, **kw) == 4
    assert all(l["customer_name"] != "Meena" for l in ls.list_recent_leads(a, **kw))
    expect_error(ls.LeadError, ls.get_lead, a, rb["lead_id"], **kw)     # A cannot open B's lead
    print("PASS: leads stay inside their own business")

    # 8. A submission token cannot be replayed on another form
    expect_error(ls.LeadError, ls.submit_lead, token_b,
                 {"Customer Name": "Other", "Phone Number": "9000000002",
                  "Email Address": "other@example.com"},
                 submission_token="sub_token_DDDDDDDDDDDD", **kw)
    print("PASS: a submission token cannot be reused on a different form")

    # 9. Old leads keep their answers when the form is edited afterwards
    fid2 = fs.create_form(a, "Second Form", **kw)
    f_extra = fs.add_field(a, fid2, "Ring Size", "short_text", **kw)
    t2 = ps.publish_form(a, fid2, **pkw)["token"]
    r2 = ls.submit_lead(t2, good_answers(**{"Ring Size": "12"}),
                        submission_token="sub_token_GGGGGGGGGGGG", **kw)
    fs.delete_field(a, f_extra, **kw)
    assert dict(ls.get_lead(a, r2["lead_id"], **kw)["responses"]) == {"Ring Size": "12"}
    print("PASS: saved answers survive later form edits")

    # 10. Phone / text edge cases
    for bad_phone in ("123", "+" + "9" * 20, "98765abc10"):
        expect_error(ls.LeadValidationError, ls.submit_lead, t2,
                     good_answers(**{"Phone Number": bad_phone}), **kw)
    long_err = expect_error(ls.LeadValidationError, ls.submit_lead, t2,
                            good_answers(**{"Ring Size": "x" * 500}), **kw)
    assert "too long" in str(long_err)
    print("PASS: bad phone numbers and over-long text are rejected")

    print("\nAll Phase 5 tests passed.")


if __name__ == "__main__":
    run()
