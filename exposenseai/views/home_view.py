"""Home page of a logged-in business (the full lead dashboard comes in Phase 6)."""
import pandas as pd
import streamlit as st

import config

from database.connection import get_db
from services import lead_service as ls
from services.lead_service import LeadError
from utils import session


def render():
    user = session.current_user()
    business_id = user["business_id"]

    st.title(f"Welcome, {user['business_name']} 👋")
    st.caption(f"Category: {user['category']}  |  Logged in as {user['email']}")

    # Real numbers from the database, filtered by THIS business only
    with get_db() as conn:
        forms = conn.execute(
            "SELECT COUNT(*) AS c FROM forms WHERE business_id = ?", (business_id,)
        ).fetchone()["c"]
        published = conn.execute(
            "SELECT COUNT(*) AS c FROM forms WHERE business_id = ? AND status = 'published'",
            (business_id,)
        ).fetchone()["c"]
    leads = ls.count_leads(business_id)

    col1, col2, col3 = st.columns(3)
    col1.metric("Your forms", forms)
    col2.metric("Published forms", published)
    col3.metric("Your leads", leads)

    st.subheader("Recent leads")
    recent = ls.list_recent_leads(business_id, limit=10)
    if not recent:
        st.info("No leads yet. Publish a form, open its QR link and submit the "
                "form to see your first lead here.")
        return

    st.dataframe(
        pd.DataFrame([{
            "Customer": r["customer_name"], "Phone": r["phone"],
            "Email": r["email"], "Intent": r["selected_intent"] or "-",
            "Form": r["form_title"], "Status": r["status"],
            f"Added ({config.TIMEZONE_LABEL})": ls.to_local_str(r["created_at"]),
        } for r in recent]),
        hide_index=True)

    st.caption("Open the 📊 Leads Dashboard in the menu for search, filters, "
               "sorting and full lead details.")
    chosen = st.selectbox(
        "View answers of a lead", [r["id"] for r in recent], index=None,
        placeholder="Select a lead",
        format_func=lambda lid: next(
            f"{r['customer_name']} ({ls.to_local_str(r['created_at'])})"
            for r in recent if r["id"] == lid))
    if chosen:
        try:
            lead = ls.get_lead(business_id, chosen)
        except LeadError as err:
            st.error(str(err))
            return
        with st.container(border=True):
            st.write(f"**{lead['customer_name']}**  ·  {lead['phone']}  ·  {lead['email']}")
            st.write(f"Selected intent: **{lead['selected_intent'] or '-'}**")
            st.caption(f"Form: {lead['form_title']} (version {lead['version_number']}) "
                       f"· Source: {lead['source']}")
            if lead["responses"]:
                for label, answer in lead["responses"]:
                    st.write(f"**{label}:** {answer}")
            else:
                st.caption("No additional answers.")
