"""WhatsApp new-lead notifications (Phase 9).

When a customer submits a form, the OWNER OF THAT BUSINESS gets a WhatsApp
message with the customer's name, phone, email and selected intent.

Two modes (chosen automatically from .env):
  mock  WHATSAPP_API_TOKEN or WHATSAPP_PHONE_NUMBER_ID is empty. Nothing is
        sent. The message is only written to notification_logs with
        status 'simulated'. The screens say clearly that it was NOT sent.
  real  both values are set. The message is sent through the WhatsApp Business
        Cloud API (Meta). Status 'sent' means "accepted by the API"; it does
        not prove the owner's phone received it.

Log statuses: simulated | sent | failed | skipped (owner has no number).
The module never raises into the caller: a notification problem must never
stop a customer's submission. Every query is filtered by business_id and the
message always goes to the number stored for THAT business.
"""
import json
import re
import urllib.error
import urllib.request

import config
from database.connection import get_db

MAX_FIELD_LENGTH = 120
_GRAPH_URL = "https://graph.facebook.com/{version}/{phone_id}/messages"


# ---------------- mode ----------------
def get_mode():
    """'real' only when BOTH credentials are present, otherwise 'mock'."""
    if config.WHATSAPP_API_TOKEN and config.WHATSAPP_PHONE_NUMBER_ID:
        return "real"
    return "mock"


# ---------------- message ----------------
def _clean(value, fallback="-"):
    """One line of text. WhatsApp template parameters may not contain line
    breaks or tabs, and customer text must not be able to break the layout."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:MAX_FIELD_LENGTH] or fallback


def build_message(business_name, customer_name, phone, email, intent,
                  form_title=None, lead_id=None):
    """The notification text (also what is stored in the log)."""
    lines = [f"New lead for {_clean(business_name)}"]
    if lead_id is not None:
        lines[0] += f" (#{lead_id})"
    lines += [
        f"Name: {_clean(customer_name)}",
        f"Phone: {_clean(phone)}",
        f"Email: {_clean(email)}",
        f"Intent: {_clean(intent, 'Not selected')}",
    ]
    if form_title:
        lines.append(f"Form: {_clean(form_title)}")
    return "\n".join(lines)


def build_payload(to_number, text, params=None):
    """The JSON body for the WhatsApp Cloud API.

    With WHATSAPP_TEMPLATE_NAME set, an approved TEMPLATE is sent (needed to
    message an owner who has not written to your number in the last 24 hours;
    the template body must have 4 variables: name, phone, email, intent).
    Without it, a plain text message is sent (works inside the 24 hour window).
    """
    to = re.sub(r"\D", "", to_number or "")     # API wants digits only: no '+'
    if config.WHATSAPP_TEMPLATE_NAME:
        p = params or ["-", "-", "-", "-"]
        return {
            "messaging_product": "whatsapp", "to": to, "type": "template",
            "template": {
                "name": config.WHATSAPP_TEMPLATE_NAME,
                "language": {"code": config.WHATSAPP_TEMPLATE_LANGUAGE},
                "components": [{"type": "body", "parameters": [
                    {"type": "text", "text": _clean(v)} for v in p]}],
            },
        }
    return {"messaging_product": "whatsapp", "to": to, "type": "text",
            "text": {"preview_url": False, "body": text}}


def _http_post(url, token, payload, timeout):
    """POST JSON and return the parsed JSON answer. Raises on any problem.

    Kept separate (and using only the standard library) so tests can replace it.
    """
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Authorization": f"Bearer {token}",
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8") or "{}")


def _send_real(to_number, text, params):
    """Send through the Cloud API. Returns (status, detail)."""
    url = _GRAPH_URL.format(version=config.WHATSAPP_API_VERSION,
                            phone_id=config.WHATSAPP_PHONE_NUMBER_ID)
    try:
        answer = _http_post(url, config.WHATSAPP_API_TOKEN,
                            build_payload(to_number, text, params),
                            config.WHATSAPP_TIMEOUT_SECONDS)
        message_id = (answer.get("messages") or [{}])[0].get("id")
        if not message_id:
            return "failed", "The API answered without a message id."
        return "sent", f"Accepted by WhatsApp API (message id {message_id}). " \
                       f"Delivery is not confirmed."
    except urllib.error.HTTPError as err:
        try:
            detail = json.loads(err.read().decode("utf-8")).get("error", {}).get("message")
        except Exception:
            detail = None
        return "failed", f"WhatsApp API error {err.code}: {(detail or err.reason)}"[:300]
    except Exception as err:                       # network down, timeout, ...
        return "failed", f"Could not reach the WhatsApp API: {err}"[:300]


# ---------------- logging ----------------
def _log(business_id, lead_id, mode, status, message, db_path=None):
    with get_db(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO notification_logs (business_id, lead_id, channel, mode, "
            "status, message) VALUES (?, ?, 'whatsapp', ?, ?, ?)",
            (business_id, lead_id, mode, status, message))
        return cur.lastrowid


def _deliver(business_id, lead_id, whatsapp_number, text, params, db_path):
    """Send (or simulate) one message and write the log row."""
    mode = get_mode()
    if not whatsapp_number:
        status, note = "skipped", ("No WhatsApp number saved for this business. "
                                   "Add it in Business Profile.")
    elif mode == "mock":
        status, note = "simulated", ("MOCK MODE: nothing was sent to WhatsApp. "
                                     "Add API credentials in .env for real sending.")
    else:
        status, note = _send_real(whatsapp_number, text, params)
    _log(business_id, lead_id, mode, status, f"{text}\n---\n{note}", db_path)
    return {"status": status, "mode": mode, "detail": note, "message": text}


# ---------------- public functions ----------------
def notify_new_lead(business_id, lead_id, db_path=None):
    """Notify the owner of `business_id` about the new lead `lead_id`.

    Never raises. Refuses (and logs nothing) if the lead does not belong to
    that business, so a message can never reach the wrong owner.
    """
    try:
        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT l.customer_name, l.phone, l.email, l.selected_intent, "
                "f.title AS form_title, b.business_name, b.whatsapp_number "
                "FROM leads l JOIN businesses b ON b.id = l.business_id "
                "JOIN forms f ON f.id = l.form_id "
                "WHERE l.id = ? AND l.business_id = ?",
                (lead_id, business_id)).fetchone()
        if row is None:
            return {"status": "error", "mode": get_mode(),
                    "detail": "Lead not found for this business."}
        text = build_message(row["business_name"], row["customer_name"], row["phone"],
                             row["email"], row["selected_intent"], row["form_title"],
                             lead_id)
        params = [row["customer_name"], row["phone"], row["email"],
                  row["selected_intent"]]
        return _deliver(business_id, lead_id, row["whatsapp_number"], text, params,
                        db_path)
    except Exception as err:
        print(f"[notify] lead {lead_id}: {err!r}")
        return {"status": "error", "mode": get_mode(), "detail": str(err)}


def send_test_notification(business_id, db_path=None):
    """Send a clearly marked test message to the owner (lead_id stays empty)."""
    try:
        with get_db(db_path) as conn:
            row = conn.execute(
                "SELECT business_name, whatsapp_number FROM businesses WHERE id = ?",
                (business_id,)).fetchone()
        if row is None:
            return {"status": "error", "mode": get_mode(), "detail": "Business not found."}
        text = build_message(row["business_name"], "Test Customer", "+910000000000",
                             "test@example.com", "TEST MESSAGE")
        return _deliver(business_id, None, row["whatsapp_number"], text,
                        ["Test Customer", "+910000000000", "test@example.com",
                         "TEST MESSAGE"], db_path)
    except Exception as err:
        print(f"[notify] test: {err!r}")
        return {"status": "error", "mode": get_mode(), "detail": str(err)}


def list_logs(business_id, limit=100, db_path=None):
    """Newest notifications of ONE business."""
    with get_db(db_path) as conn:
        rows = conn.execute(
            "SELECT n.id, n.lead_id, l.customer_name, n.mode, n.status, n.message, "
            "n.created_at FROM notification_logs n "
            "LEFT JOIN leads l ON l.id = n.lead_id "
            "WHERE n.business_id = ? ORDER BY n.id DESC LIMIT ?",
            (business_id, int(limit))).fetchall()
    return [dict(r) for r in rows]


def get_log_counts(business_id, db_path=None):
    """{'simulated': n, 'sent': n, 'failed': n, 'skipped': n} for one business."""
    counts = {"simulated": 0, "sent": 0, "failed": 0, "skipped": 0}
    with get_db(db_path) as conn:
        for r in conn.execute(
                "SELECT status, COUNT(*) AS n FROM notification_logs "
                "WHERE business_id = ? GROUP BY status", (business_id,)):
            counts[r["status"]] = r["n"]
    return counts
