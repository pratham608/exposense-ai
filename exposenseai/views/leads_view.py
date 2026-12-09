"""Leads Dashboard page (Phase 6).

Two screens inside one page:
  * list   - overview cards, search, filters, sorting, table, CSV export
  * detail - one lead: contact info, AI result, status/follow-up, answers, notes

Every query goes through lead_service, which always filters by the logged-in
business_id, so an owner can only ever see their own leads.
"""
import math

import pandas as pd
import streamlit as st

import config
from services import ai_service
from services import lead_service as ls
from services.lead_service import LeadError
from utils import session

_DETAIL = "lead_detail_id"      # session key: which lead is open (None = list)
_FLASH = "lead_flash"           # one-time success message shown after a rerun
_FILTER_KEYS = {                # widget key -> value used by "Clear filters"
    "ld_search": "", "ld_cats": [], "ld_intents": [], "ld_status": [],
    "ld_follow": [], "ld_from": None, "ld_to": None,
    "ld_sort": "Date Added", "ld_desc": True, "ld_page": 1,
}


def render():
    business_id = session.current_user()["business_id"]
    if st.session_state.get(_DETAIL):
        _render_detail(business_id, st.session_state[_DETAIL])
    else:
        _render_list(business_id)


# ---------------------------------------------------------------- helpers
def _clear_filters():
    for key, value in _FILTER_KEYS.items():
        st.session_state[key] = value


def _first_page():
    st.session_state["ld_page"] = 1


def _run_ai(business_id, only_unscored):
    """Analyse leads with the AI, then show the result after a rerun."""
    with st.spinner("Analysing leads..."):
        try:
            result = ai_service.analyze_leads(business_id, only_unscored=only_unscored)
        except Exception as err:
            print(f"[ai] bulk analysis failed: {err!r}")
            st.error("The AI analysis could not run. Please try again.")
            return
    message = f"AI analysed {result['analyzed']} lead(s)."
    if result["failed"]:
        message += f" {result['failed']} could not be analysed."
    st.session_state[_FLASH] = message
    st.rerun()


def _show_flash():
    message = st.session_state.pop(_FLASH, None)
    if message:
        st.success(message)


def _csv_safe(value):
    """Stop spreadsheet formula injection: a customer could type =HYPERLINK(...)
    as their name. A leading ' makes Excel treat it as plain text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        return "'" + value
    return value


def _fmt_score(value):
    return "-" if value is None else round(value, 1)


def _fmt_prob(value):
    return "-" if value is None else f"{value * 100:.0f}%"


def _table_row(r):
    return {
        "Customer Name": r["customer_name"], "Phone": r["phone"],
        "Email": r["email"], "Intent": r["selected_intent"] or "-",
        "Lead Score": _fmt_score(r["lead_score"]),
        "Lead Category": r["lead_category"] or ls.NOT_SCORED,
        "Conversion Probability": _fmt_prob(r["conversion_probability"]),
        "Next Best Action": r.get("next_best_action") or "-",
        "Status": r["status"], "Follow-up Status": r["follow_up_status"],
        "Date Added": r["created_local"],
    }


# ---------------------------------------------------------------- list screen
def _render_list(business_id):
    st.title("📊 Leads Dashboard")
    _show_flash()

    # --- overview cards (real counts) ---
    ov = ls.get_overview(business_id)
    cards = st.columns(6)
    cards[0].metric("Total Leads", ov["total"])
    cards[1].metric("Hot Leads", ov["hot"])
    cards[2].metric("Warm Leads", ov["warm"])
    cards[3].metric("Cold Leads", ov["cold"])
    cards[4].metric("New Leads", ov["new"])
    cards[5].metric("Pending Follow-ups", ov["pending_follow_ups"])
    needs_analysis = ls.count_needs_analysis(business_id)
    if needs_analysis:
        st.caption(f"{needs_analysis} lead(s) still need an AI analysis "
                   f"(score and next best action). Use the button below.")

    if ov["total"] == 0:
        st.info("No leads yet. Publish a form, open its QR link and submit it "
                "to see your first lead here.")
        return

    # --- AI analysis buttons (Phase 7) ---
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("🤖 Analyse unscored leads", disabled=needs_analysis == 0):
        _run_ai(business_id, only_unscored=True)
    if b2.button("🔄 Re-analyse all leads"):
        _run_ai(business_id, only_unscored=False)

    # --- what to do next (Phase 8) ---
    summary = ls.get_action_summary(business_id)
    if summary:
        with st.expander("💡 What to do next: recommended actions for open leads",
                         expanded=True):
            cols = st.columns(len(summary))
            for col, (action, count) in zip(cols, summary):
                col.metric(action, count)
            st.caption("Counted from the newest AI suggestion of every lead that is "
                       "not Converted or Lost. Open a lead to see the reason.")

    # --- search + filters ---
    st.subheader("Find leads")
    st.text_input("Search by name, phone, email or intent", key="ld_search",
                  on_change=_first_page)
    f1, f2, f3, f4 = st.columns(4)
    f1.multiselect("Lead category", ls.CATEGORIES + [ls.NOT_SCORED],
                   key="ld_cats", on_change=_first_page)
    f2.multiselect("Customer intent", ls.list_intents(business_id),
                   key="ld_intents", on_change=_first_page)
    f3.multiselect("Lead status", ls.LEAD_STATUSES, key="ld_status",
                   on_change=_first_page)
    f4.multiselect("Follow-up status", ls.FOLLOW_UP_STATUSES, key="ld_follow",
                   on_change=_first_page)
    d1, d2, d3, d4 = st.columns(4)
    d1.date_input("Added from", value=None, key="ld_from", on_change=_first_page)
    d2.date_input("Added until", value=None, key="ld_to", on_change=_first_page)
    d3.selectbox("Sort by", list(ls.SORT_COLUMNS), key="ld_sort",
                 on_change=_first_page)
    d4.checkbox("Highest / newest first", value=True, key="ld_desc",
                on_change=_first_page)
    st.button("Clear filters", on_click=_clear_filters)

    filters = dict(
        search=st.session_state.get("ld_search", ""),
        categories=st.session_state.get("ld_cats", []),
        intents=st.session_state.get("ld_intents", []),
        statuses=st.session_state.get("ld_status", []),
        follow_ups=st.session_state.get("ld_follow", []),
        date_from=st.session_state.get("ld_from"),
        date_to=st.session_state.get("ld_to"),
        sort_by=st.session_state.get("ld_sort", "Date Added"),
        descending=st.session_state.get("ld_desc", True),
    )
    if filters["date_from"] and filters["date_to"] and \
            filters["date_from"] > filters["date_to"]:
        st.warning("'Added from' is after 'Added until', so nothing can match.")

    # --- page number (kept inside the valid range) ---
    size = config.DASHBOARD_PAGE_SIZE
    total = ls.search_leads(business_id, page=1, page_size=1, **filters)["total"]
    pages = max(1, math.ceil(total / size))
    st.session_state["ld_page"] = min(max(st.session_state.get("ld_page", 1), 1), pages)
    if pages > 1:
        st.number_input(f"Page (1-{pages})", min_value=1, max_value=pages,
                        step=1, key="ld_page")
    page = st.session_state["ld_page"]

    try:
        result = ls.search_leads(business_id, page=page, page_size=size, **filters)
    except LeadError as err:
        st.error(str(err))
        return
    rows = result["rows"]

    st.subheader(f"Leads ({result['total']} found)")
    if not rows:
        st.info("No leads match these filters. Try clearing some filters.")
        return
    st.dataframe(pd.DataFrame([_table_row(r) for r in rows]), hide_index=True)
    st.caption(f"Dates are shown in {config.TIMEZONE_LABEL}. Lead Score, "
               f"Category and Conversion Probability are produced by a DEMO AI "
               f"model trained on synthetic data. They show '-' until a lead "
               f"has been analysed, and are not guaranteed sales predictions.")

    # --- open a lead ---
    c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
    chosen = c1.selectbox(
        "Open lead details", [r["id"] for r in rows], index=None,
        placeholder="Select a lead from this page",
        format_func=lambda lid: next(
            f"{r['customer_name']}  ·  {r['phone']}  ·  {r['created_local']}"
            for r in rows if r["id"] == lid))
    if c2.button("Open details", disabled=chosen is None):
        st.session_state[_DETAIL] = chosen
        st.rerun()

    # --- CSV export of ALL matching leads (not only this page) ---
    everything = ls.search_leads(business_id, page_size=None, **filters)["rows"]
    csv = pd.DataFrame([{k: _csv_safe(v) for k, v in _table_row(r).items()}
                        for r in everything]).to_csv(index=False)
    st.download_button("⬇️ Download these leads as CSV", csv,
                       file_name="leads.csv", mime="text/csv")


# ---------------------------------------------------------------- detail screen
def _render_explanation(business_id, lead_id):
    """'Why this score?' - breakdown and NLP evidence, calculated now."""
    try:
        info = ai_service.explain_lead(business_id, lead_id)
    except Exception as err:
        print(f"[ai] explanation failed for lead {lead_id}: {err!r}")
        return
    with st.expander("Why this score? (breakdown and text analysis)"):
        st.dataframe(pd.DataFrame(
            [{"Factor": label, "Points": round(points, 1), "Maximum": maximum}
             for label, points, maximum in info["components"]]), hide_index=True)
        st.caption("Calculated now from the lead's current data. Score = sum of "
                   "the points. Hot >= "
                   f"{config.HOT_THRESHOLD}, Warm >= {config.WARM_THRESHOLD}, "
                   "otherwise Cold.")
        if info["has_text"]:
            st.write(f"**Purchase intent in the text (NLP):** "
                     f"{info['features']['nlp_intent'] * 100:.0f}%")
            if info["inferred_intent"]:
                st.write(f"**Inferred intent:** {info['inferred_intent']} "
                         f"(matched words: {', '.join(info['intent_evidence'])}; "
                         f"source: {info['intent_source']})")
            if info["product_interests"]:
                st.write("**Product interests mentioned:** "
                         + ", ".join(info["product_interests"]))
        else:
            st.caption("No notes or long-text answers yet, so the NLP step used a "
                       "neutral value. Add a note about your conversation to "
                       "improve the analysis.")


def _render_next_action(insight):
    """The suggested next step for the owner, with the reason (Phase 8)."""
    action = insight.get("next_best_action")
    if not action:
        st.info("No next-best-action yet. Click 'Run / refresh AI analysis' above.")
        return
    with st.container(border=True):
        st.markdown(f"#### 💡 Next best action: {action}")
        st.write(insight.get("action_reason") or "")
        st.caption("A rule-based suggestion built from this lead's real data "
                   "(see 'AI Model Info' for all rules). You decide what to do.")


def _close_detail():
    st.session_state[_DETAIL] = None


def _render_detail(business_id, lead_id):
    st.button("← Back to all leads", on_click=_close_detail)
    try:
        lead = ls.get_lead(business_id, lead_id)
    except LeadError as err:
        st.error(str(err))
        return

    st.title(f"👤 {lead['customer_name']}")
    _show_flash()

    # --- contact + origin ---
    with st.container(border=True):
        c1, c2, c3 = st.columns(3)
        c1.write(f"**Phone**\n\n{lead['phone']}")
        c2.write(f"**Email**\n\n{lead['email']}")
        c3.write(f"**Selected intent**\n\n{lead['selected_intent'] or '-'}")
        st.caption(f"Form: {lead['form_title']} (version {lead['version_number']})  ·  "
                   f"Source: {lead['source']}  ·  "
                   f"Added: {lead['created_local']} {config.TIMEZONE_LABEL}")

    # --- AI lead intelligence (Phase 7) ---
    st.subheader("AI lead intelligence")
    if st.button("🤖 Run / refresh AI analysis", key=f"ai_run_{lead_id}"):
        try:
            ai_service.analyze_lead(business_id, lead_id)
        except Exception as err:
            print(f"[ai] analysis failed for lead {lead_id}: {err!r}")
            st.error("The AI analysis could not run. Please try again.")
        else:
            st.session_state[_FLASH] = "AI analysis updated."
            st.rerun()
    insight = lead["insight"]
    if insight is None:
        st.info("This lead has not been analysed by the AI yet. "
                "Click the button above.")
    else:
        a1, a2, a3 = st.columns(3)
        a1.metric("Lead score (0-100)", _fmt_score(insight["lead_score"]))
        a2.metric("Category", insight["lead_category"] or "-")
        a3.metric("Conversion probability", _fmt_prob(insight["conversion_probability"]))
        _render_next_action(insight)
        st.write(f"**Intent selected by customer:** {lead['selected_intent'] or '-'}")
        st.write(f"**Intent inferred by AI from text:** "
                 f"{insight['inferred_intent'] or 'Not enough text to infer an intent'}")
        if insight["is_demo_model"]:
            st.caption("⚠️ The conversion probability comes from a demo model "
                       "trained on synthetic data. It is an illustration, not a "
                       "guaranteed sales prediction.")
        _render_explanation(business_id, lead_id)

    # --- status / follow-up ---
    st.subheader("Status and follow-up")
    current_date = None
    if lead["follow_up_date"]:
        current_date = pd.Timestamp(lead["follow_up_date"]).date()
    with st.form(f"ld_status_form_{lead_id}"):
        s1, s2, s3 = st.columns(3)
        status = s1.selectbox("Lead status", ls.LEAD_STATUSES,
                              index=ls.LEAD_STATUSES.index(lead["status"]))
        follow = s2.selectbox("Follow-up status", ls.FOLLOW_UP_STATUSES,
                              index=ls.FOLLOW_UP_STATUSES.index(lead["follow_up_status"]))
        follow_date = s3.date_input("Follow-up date (optional)", value=current_date)
        saved = st.form_submit_button("Save changes")
    if saved:
        try:
            ls.update_lead(business_id, lead_id, status, follow, follow_date)
        except LeadError as err:
            st.error(str(err))
        else:
            st.session_state[_FLASH] = "Lead updated."
            st.rerun()

    # --- custom answers ---
    st.subheader("Customer's answers")
    if lead["responses"]:
        for label, answer in lead["responses"]:
            st.write(f"**{label}:** {answer}")
    else:
        st.caption("The customer did not fill any additional fields.")

    # --- internal notes ---
    st.subheader("Internal notes")
    st.caption("Only you can see these notes. The customer never sees them.")
    with st.form(f"ld_note_form_{lead_id}", clear_on_submit=True):
        text = st.text_area("Add a note (e.g. what the customer said on the call)")
        added = st.form_submit_button("Add note")
    if added:
        try:
            ls.add_note(business_id, lead_id, text)
        except LeadError as err:
            st.error(str(err))
        else:
            st.session_state[_FLASH] = "Note added."
            st.rerun()

    for note in ls.list_notes(business_id, lead_id):
        with st.container(border=True):
            st.write(note["note_text"])
            n1, n2 = st.columns([4, 1])
            n1.caption(f"{note['created_local']} {config.TIMEZONE_LABEL}")
            if n2.button("Delete", key=f"del_note_{note['id']}"):
                try:
                    ls.delete_note(business_id, note["id"])
                except LeadError as err:
                    st.error(str(err))
                else:
                    st.session_state[_FLASH] = "Note deleted."
                    st.rerun()
