"""Phase 9 tests: WhatsApp notifications (mock mode, real mode with a fake API).

Run from the project root with:  python -m tests.test_notifications
The real WhatsApp API is NEVER contacted: _http_post is replaced by a fake.
"""
import os
import tempfile
import urllib.error
from pathlib import Path

import config
from database.connection import get_db
from database.schema import init_db
from services import auth_service as auth
from services import form_service as fs
from services import lead_service as ls
from services import notification_service as ns
from services import publish_service as ps

BASE = "http://localhost:8501"


def run():
    tmp = tempfile.mkdtemp()
    config.ML_ARTIFACT_DIR = Path(tmp) / "artifacts"
    config.AUTO_ANALYZE_LEADS = False            # this test is about notifications
    config.NOTIFY_NEW_LEADS = True
    config.WHATSAPP_API_TOKEN = ""
    config.WHATSAPP_PHONE_NUMBER_ID = ""
    config.WHATSAPP_TEMPLATE_NAME = ""
    db = os.path.join(tmp, "test.db")
    init_db(db)
    kw = dict(db_path=db)

    A = auth.register_business_owner("a@example.com", "secret123", "Shine Jewels",
                                     "Jewellery", "+919876543210", db_path=db)
    B = auth.register_business_owner("b@example.com", "secret123", "Home Realty",
                                     "Real Estate", None, db_path=db)   # no number
    a, b = A["business_id"], B["business_id"]
    fid_a = fs.create_form(a, "Jewellery Enquiry", **kw)
    fid_b = fs.create_form(b, "Property Enquiry", **kw)
    tok_a = ps.publish_form(a, fid_a, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]
    tok_b = ps.publish_form(b, fid_b, base_url=BASE, qr_dir=Path(tmp) / "qr", db_path=db)["token"]

    def submit(tok, n, name=None):
        return ls.submit_lead(tok, {"Customer Name": name or f"Customer {n}",
                                    "Phone Number": f"90000000{n:02d}",
                                    "Email Address": f"c{n}@example.com"},
                              submission_token=f"tok_{n:020d}", **kw)

    # 1. Mock mode: simulated, honest, correct content ------------------------
    assert ns.get_mode() == "mock"
    r1 = submit(tok_a, 1, name="Priya Sharma")
    logs = ns.list_logs(a, **kw)
    assert len(logs) == 1
    log = logs[0]
    assert (log["mode"], log["status"], log["lead_id"]) == ("mock", "simulated", r1["lead_id"])
    for part in ("Priya Sharma", "9000000001", "c1@example.com", "Shine Jewels",
                 "Jewellery Enquiry", "Intent:"):
        assert part in log["message"], part
    assert "nothing was sent" in log["message"].lower()
    assert ns.get_log_counts(a, **kw)["sent"] == 0          # a mock is never 'sent'
    print("PASS: mock mode logs a simulated notification and never claims 'sent'")

    # 2. Right owner only; business without a number is skipped ---------------
    r2 = submit(tok_b, 2)
    assert [x["lead_id"] for x in ns.list_logs(a, **kw)] == [r1["lead_id"]]
    logs_b = ns.list_logs(b, **kw)
    assert len(logs_b) == 1 and logs_b[0]["status"] == "skipped"
    assert "No WhatsApp number" in logs_b[0]["message"]
    wrong = ns.notify_new_lead(a, r2["lead_id"], **kw)      # B's lead, A's id
    assert wrong["status"] == "error"
    assert len(ns.list_logs(a, **kw)) == 1                  # nothing logged for A
    print("PASS: notification goes to the right business; no number = skipped")

    # 3. Duplicate submission = no second notification ------------------------
    dup = submit(tok_a, 1, name="Priya Sharma")
    assert dup["duplicate"] is True
    assert len(ns.list_logs(a, **kw)) == 1
    print("PASS: duplicate submission sends no second notification")

    # 4. A broken notification never blocks the customer ----------------------
    original = ns.notify_new_lead
    ns.notify_new_lead = lambda *args, **kwargs: 1 / 0
    try:
        r4 = submit(tok_a, 4)
    finally:
        ns.notify_new_lead = original
    assert r4["duplicate"] is False and ls.count_leads(a, **kw) == 2
    config.NOTIFY_NEW_LEADS = False
    count_before = len(ns.list_logs(a, **kw))
    submit(tok_a, 5)
    assert len(ns.list_logs(a, **kw)) == count_before       # switched off = no log
    config.NOTIFY_NEW_LEADS = True
    print("PASS: notification errors never stop a submission; switch works")

    # 5. Message cleaning --------------------------------------------------------
    msg = ns.build_message("Shop", "Evil\nName\twith   spaces", "+911", "e@x.com",
                           "A" * 500, "Form", 7)
    assert "\t" not in msg and msg.count("\n") == 5          # only OUR line breaks
    assert len(msg.split("\n")[4]) <= len("Intent: ") + ns.MAX_FIELD_LENGTH
    assert "Not selected" in ns.build_message("S", "N", "1", "e", None)
    print("PASS: customer text cannot break the message layout")

    # 6. Real mode with a FAKE API -------------------------------------------------
    config.WHATSAPP_API_TOKEN = "fake-token"
    config.WHATSAPP_PHONE_NUMBER_ID = "123456"
    assert ns.get_mode() == "real"
    calls = []

    def fake_ok(url, token, payload, timeout):
        calls.append((url, token, payload, timeout))
        return {"messages": [{"id": "wamid.TEST123"}]}

    ns._http_post = fake_ok
    r6 = submit(tok_a, 6, name="Real Customer")
    url, token, payload, timeout = calls[0]
    assert url == "https://graph.facebook.com/v20.0/123456/messages"
    assert token == "fake-token" and timeout == config.WHATSAPP_TIMEOUT_SECONDS
    assert payload["to"] == "919876543210" and payload["type"] == "text"   # no '+'
    assert "Real Customer" in payload["text"]["body"]
    newest = ns.list_logs(a, **kw)[0]
    assert (newest["mode"], newest["status"]) == ("real", "sent")
    assert "wamid.TEST123" in newest["message"] and "not confirmed" in newest["message"]
    assert "fake-token" not in newest["message"]            # secrets are never logged
    print("PASS: real mode builds the correct API request and logs 'sent'")

    # 7. Real mode failures are logged honestly -----------------------------------
    def fake_http_error(url, token, payload, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    ns._http_post = fake_http_error
    submit(tok_a, 7)
    failed = ns.list_logs(a, **kw)[0]
    assert failed["status"] == "failed" and "401" in failed["message"]

    def fake_down(url, token, payload, timeout):
        raise TimeoutError("timed out")

    ns._http_post = fake_down
    submit(tok_a, 8)
    assert ns.list_logs(a, **kw)[0]["status"] == "failed"
    ns._http_post = lambda *x: {}                           # answer without message id
    submit(tok_a, 9)
    assert ns.list_logs(a, **kw)[0]["status"] == "failed"
    assert ls.count_leads(a, **kw) >= 7                     # leads were all saved
    print("PASS: API errors, timeouts and bad answers are logged as failed")

    # 8. Template mode and test message ---------------------------------------------
    config.WHATSAPP_TEMPLATE_NAME = "new_lead_alert"
    ns._http_post = fake_ok
    calls.clear()
    res = ns.send_test_notification(a, **kw)
    body = calls[0][2]
    assert res["status"] == "sent" and body["type"] == "template"
    assert body["template"]["name"] == "new_lead_alert"
    assert len(body["template"]["components"][0]["parameters"]) == 4
    assert ns.list_logs(a, **kw)[0]["lead_id"] is None
    config.WHATSAPP_TEMPLATE_NAME = ""
    print("PASS: template mode and test notification")

    # 9. Counts and isolation ---------------------------------------------------------
    counts_a = ns.get_log_counts(a, **kw)
    assert counts_a["simulated"] == 1 and counts_a["sent"] == 2 and counts_a["failed"] == 3
    assert ns.get_log_counts(b, **kw)["skipped"] == 1
    assert all(x["lead_id"] != r2["lead_id"] for x in ns.list_logs(a, **kw))
    with get_db(db) as conn:                                 # DB allows only mock/real
        try:
            conn.execute("INSERT INTO notification_logs (business_id, mode, status) "
                         "VALUES (?, 'pretend', 'sent')", (a,))
            raise AssertionError("invalid mode was accepted")
        except Exception as err:
            assert "CHECK" in str(err).upper() or "constraint" in str(err).lower()
    print("PASS: counts are per business; database enforces mock/real")

    print("\nAll Phase 9 tests passed.")


if __name__ == "__main__":
    run()
