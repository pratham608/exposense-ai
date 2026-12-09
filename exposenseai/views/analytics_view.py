"""Analytics dashboard (Phase 10): charts built from the business's real data."""
import pandas as pd
import plotly.express as px
import streamlit as st

from services import analytics_service as an
from utils import session

CATEGORY_COLORS = {"Hot": "#e5484d", "Warm": "#f5a524", "Cold": "#3b82f6",
                   "Not scored": "#9ca3af"}


def _bar(df, x, y, horizontal=False, title=None):
    """A simple bar chart with the project's look."""
    fig = px.bar(df, x=y if horizontal else x, y=x if horizontal else y,
                 orientation="h" if horizontal else "v", title=title)
    fig.update_layout(margin=dict(l=10, r=10, t=40, b=10), height=320)
    if horizontal:
        fig.update_yaxes(autorange="reversed")      # biggest bar on top
    return fig


def _two_column_chart(rows, label, title, horizontal=True, empty_text="No data yet."):
    if not rows:
        st.info(f"{title}: {empty_text}")
        return
    df = pd.DataFrame(rows, columns=[label, "Leads"])
    st.plotly_chart(_bar(df, label, "Leads", horizontal=horizontal, title=title),
                    use_container_width=True)


def render():
    user = session.current_user()
    business_id = user["business_id"]
    st.title("📈 Analytics")

    days = st.selectbox("Lead generation trend period", [7, 14, 30, 90, 180],
                        index=2, format_func=lambda d: f"Last {d} days")
    data = an.get_analytics(business_id, days=days)

    if data["total_enquiries"] == 0:
        st.info("No leads yet. Charts appear when customers submit your form.")
        return

    # --- overview numbers ---
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Total enquiries", data["total_enquiries"])
    c2.metric(f"Last {days} days", data["period_enquiries"])
    c3.metric("Pending follow-ups", data["pending_follow_ups"])
    c4.metric("Overdue follow-ups", data["overdue_follow_ups"],
              help="Pending follow-ups whose planned date is today or earlier.")

    # --- trend ---
    trend = pd.DataFrame(data["trend"], columns=["Date", "Leads"])
    fig = px.line(trend, x="Date", y="Leads", markers=True,
                  title=f"New leads per day (last {days} days)")
    fig.update_layout(margin=dict(l=10, r=10, t=40, b=10), height=320)
    st.plotly_chart(fig, use_container_width=True)

    # --- category + status ---
    left, right = st.columns(2)
    with left:
        cat = pd.DataFrame(list(data["categories"].items()), columns=["Category", "Leads"])
        cat = cat[cat["Leads"] > 0]
        fig = px.pie(cat, names="Category", values="Leads", hole=0.45,
                     color="Category", color_discrete_map=CATEGORY_COLORS,
                     title="Hot / Warm / Cold")
        fig.update_layout(margin=dict(l=10, r=10, t=40, b=10), height=320)
        st.plotly_chart(fig, use_container_width=True)
        if data["categories"]["Not scored"]:
            st.caption("'Not scored' leads have no AI result yet. Use the "
                       "analyse button on the Leads Dashboard.")
    with right:
        _two_column_chart(list(data["statuses"].items()), "Status", "Lead status",
                          horizontal=False)

    # --- intents + products ---
    left, right = st.columns(2)
    with left:
        _two_column_chart(data["intents"], "Intent", "Most selected customer intents")
    with right:
        _two_column_chart(
            data["products"], "Product / service", "Popular products and services",
            empty_text="no product words found yet in notes or customer answers.")
        st.caption("Found by keyword NLP in the owner's notes and the customers' "
                   "answers. Each product counts once per lead.")

    # --- sources + forms ---
    left, right = st.columns(2)
    with left:
        _two_column_chart(data["sources"], "Source", "Lead sources", horizontal=False)
    with right:
        _two_column_chart(data["forms"], "Form", "Leads per form")

    # --- conversion ---
    st.subheader("Conversion")
    conv = data["conversion"]
    c1, c2, c3 = st.columns(3)
    c1.metric("Marked Converted (actual)", conv["converted"])
    c2.metric("Converted share of all leads (actual)",
              f"{conv['actual_rate'] * 100:.1f}%" if conv["actual_rate"] is not None else "-")
    c3.metric("Average estimated probability",
              f"{conv['avg_estimated_probability'] * 100:.1f}%"
              if conv["avg_estimated_probability"] is not None else "-",
              help="Average of the demo model's estimates over all scored leads.")
    if conv["open_scored_leads"]:
        st.write(f"**Expected conversions among {conv['open_scored_leads']} open scored "
                 f"leads (model estimate): about {conv['expected_conversions_open']:.1f}**")
    st.caption("'Actual' numbers come from the status you set on each lead. "
               "'Estimated' numbers come from the demo model trained on synthetic "
               "data: they help rank leads and are NOT a guaranteed sales forecast.")

    # --- report ---
    report = pd.DataFrame(an.report_rows(data), columns=["Section", "Item", "Value"])
    st.download_button("⬇️ Download report (CSV)", report.to_csv(index=False),
                       file_name="exposenseai_analytics.csv", mime="text/csv")
