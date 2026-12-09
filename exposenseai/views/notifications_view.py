"""Notifications page (Phase 9): mode, test message and the notification log."""
import pandas as pd
import streamlit as st

import config
from services import auth_service, notification_service as ns
from utils import session

# Plain-language label for every log status (honest about mock vs real)
_STATUS_LABEL = {
    ("mock", "simulated"): "🧪 Simulated (NOT sent to WhatsApp)",
    ("real", "sent"): "✅ Accepted by WhatsApp API (delivery not confirmed)",
    ("mock", "skipped"): "⚪ Skipped (no WhatsApp number)",
    ("real", "skipped"): "⚪ Skipped (no WhatsApp number)",
    ("mock", "failed"): "❌ Failed",
    ("real", "failed"): "❌ Failed",
}


def _local_time(utc_text):
    """Stored UTC text -> local time text (same offset as the lead dashboard)."""
    try:
        ts = pd.to_datetime(utc_text) + pd.Timedelta(minutes=config.TIMEZONE_OFFSET_MINUTES)
        return ts.strftime("%d %b %Y, %H:%M") + f" {config.TIMEZONE_LABEL}"
    except Exception:
        return utc_text


def render():
    user = session.current_user()
    business_id = user["business_id"]
    st.title("🔔 WhatsApp Notifications")

    # --- mode banner: never pretend a mock message is real ---
    if ns.get_mode() == "real":
        st.success("**Real mode.** New-lead messages are sent through the WhatsApp "
                   "Business API. 'Accepted' means WhatsApp took the message; it does "
                   "not prove your phone received it.")
    else:
        st.warning("**Mock mode.** No WhatsApp credentials are set in `.env`, so "
                   "messages are only SIMULATED and written to the log below. "
                   "Nothing is sent to your phone.")

    profile = auth_service.get_business_profile(user["user_id"])
    number = profile["whatsapp_number"]
    if number:
        st.write(f"**Notifications go to:** {number}")
    else:
        st.error("No WhatsApp number is saved for your business. Add it in "
                 "**Business Profile**, otherwise notifications are skipped.")

    # --- test message ---
    if st.button("Send a test notification"):
        result = ns.send_test_notification(business_id)
        if result["status"] == "sent":
            st.success(result["detail"])
        elif result["status"] == "simulated":
            st.info(result["detail"])
        else:
            st.error(result["detail"])

    # --- counts + log ---
    counts = ns.get_log_counts(business_id)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Simulated", counts["simulated"])
    c2.metric("Accepted by API", counts["sent"])
    c3.metric("Failed", counts["failed"])
    c4.metric("Skipped", counts["skipped"])

    st.subheader("Notification log")
    logs = ns.list_logs(business_id)
    if not logs:
        st.info("No notifications yet. They appear here when a customer submits "
                "your form.")
        return
    st.dataframe(pd.DataFrame([{
        "Time": _local_time(r["created_at"]),
        "Lead": f"#{r['lead_id']} {r['customer_name']}" if r["lead_id"] else "Test message",
        "Result": _STATUS_LABEL.get((r["mode"], r["status"]), r["status"]),
        "Message": (r["message"] or "").replace("\n", " | "),
    } for r in logs]), hide_index=True, use_container_width=True)
    st.caption("Showing the newest 100 entries of your business only.")
